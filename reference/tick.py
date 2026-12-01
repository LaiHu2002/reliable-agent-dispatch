#!/usr/bin/env python3
"""The driver of the loop: a plain script run every 2 minutes by cron/launchd. No AI inside.

One round, each step isolated (a failing step is logged and the next one still runs):
  1. auto-decide   ordinary decisions unanswered for 3 minutes follow the recommendation
  2. dispatch      new tickets get a fresh top-level worker session (runner from the ticket)
  3. resume        a worker that died or went quiet is woken up on the SAME ticket, not replaced
  4. flag          a ticket nobody moved for 15 minutes is flagged; a flag left for 30 minutes
                   wakes the coordinator (an AI that only judges blockers, never writes code)
  5. sentinel      deterministic checks on the pipeline itself; findings become self-heal tickets
  6. board         render BOARD.md for humans and pet.json for the desktop pet, outside any lock

Install (macOS launchd or cron):
  */2 * * * * cd /path/to/reference && python3 tick.py --root ./ledger >> tick.log 2>&1
"""
import argparse
import json
import os
import shlex
import subprocess
import sys
import traceback
from datetime import timedelta
from pathlib import Path

from ledger import HARD_ACTIONS, Ledger, now, parse, stamp
import sentinel

HERE = Path(__file__).resolve().parent
AUTO_DECIDE_AFTER = timedelta(minutes=3)
QUIET_AFTER = timedelta(minutes=15)
COORDINATOR_AFTER = timedelta(minutes=30)
HARD_REMIND_EVERY = timedelta(hours=2)


def load_runners(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def log(step, **facts):
    print(json.dumps({'at': stamp(), 'step': step, **facts}, ensure_ascii=False), flush=True)


def alive(worker):
    if not worker.startswith('pid:'):
        return True  # session-based runners: trust the ledger's updated_at instead
    try:
        os.kill(int(worker[4:]), 0)
        return True
    except (OSError, ValueError):
        return False


def launch(ledger, item, runners, mode):
    """Start a worker in the background and record its handle on the ticket."""
    spec = runners[item.get('runner') or 'codex']
    logs = ledger.root / 'logs'
    logs.mkdir(exist_ok=True)
    prompt = logs / f"{item['id']}.prompt.md"
    capsule = Path(item['capsule']).read_text(encoding='utf-8') if item.get('capsule') else ''
    lead = ('Continue this ticket. Read its history in the ledger first; do not start over.'
            if mode == 'resume' else 'You own this ticket end to end.')
    prompt.write_text(
        f"{lead}\n\nTicket: {item['id']}\nTitle: {item['title']}\nLedger file: {ledger.path(item['id'])}\n\n"
        f"{capsule}\n\nWhen you need a decision, use `ledger.py ask` with a recommendation and keep working on "
        f"everything that does not depend on it. When done, set the ticket to awaiting_release or done.\n",
        encoding='utf-8')
    cmd = spec['start'].format(prompt_file=shlex.quote(str(prompt)), id=item['id'],
                               workdir=shlex.quote(spec.get('workdir', str(HERE))))
    out = open(logs / f"{item['id']}.log", 'a')
    proc = subprocess.Popen(cmd, shell=True, stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
    ledger.update(item['id'], mode, 'tick', worker=f'pid:{proc.pid}', last_launch=stamp())
    log(mode, id=item['id'], runner=item.get('runner'), pid=proc.pid)


def auto_decide(ledger, runners, t):
    for item in ledger.items():
        if item['state'] != 'needs_user' or not item.get('asked_at'):
            continue
        waited = t - parse(item['asked_at'])
        if item.get('action', 'normal') in HARD_ACTIONS:
            last = parse(item.get('reminded_at') or item['asked_at'])
            if t - last >= HARD_REMIND_EVERY:
                ledger.update(item['id'], 'remind', 'tick', reminded_at=stamp())
                log('remind_hard_approval', id=item['id'], question=item.get('question'))
            continue
        if waited >= AUTO_DECIDE_AFTER:
            ledger.update(item['id'], 'auto_decided', 'tick', state='working',
                          decision=item.get('recommendation'), worker='',
                          detail='no reply in 3 minutes, followed the recommendation')
            log('auto_decided', id=item['id'], decision=item.get('recommendation'))


def dispatch_and_resume(ledger, runners, t):
    for item in ledger.items():
        if item['state'] != 'working':
            continue
        if not item.get('worker'):
            launch(ledger, item, runners, 'dispatch')
        elif not alive(item['worker']) and t - parse(item['updated_at']) >= timedelta(minutes=2):
            launch(ledger, item, runners, 'resume')


def flag_and_escalate(ledger, runners, t):
    quiet = [i for i in ledger.items()
             if i['state'] == 'working' and t - parse(i['updated_at']) >= QUIET_AFTER]
    for item in quiet:
        if not item.get('flagged_at'):
            ledger.update(item['id'], 'flag', 'tick', flagged_at=stamp())
    overdue = [i for i in quiet if i.get('flagged_at') and t - parse(i['flagged_at']) >= COORDINATOR_AFTER]
    if overdue and 'coordinator' in runners:
        note = ledger.root / 'logs' / 'coordinator.prompt.md'
        note.parent.mkdir(exist_ok=True)
        note.write_text('These tickets have been stuck for 30+ minutes. For each: judge why, then either wake '
                        'the owner with a new approach, move it to another machine/entry, or write an ask with a '
                        'recommendation. Do not write code yourself.\n\n' +
                        '\n'.join(f"- {i['id']}: {i['title']} (ledger: {ledger.path(i['id'])})" for i in overdue),
                        encoding='utf-8')
        cmd = runners['coordinator']['start'].format(prompt_file=shlex.quote(str(note)), id='coordinator',
                                                     workdir=shlex.quote(str(HERE)))
        subprocess.Popen(cmd, shell=True, start_new_session=True,
                         stdout=open(ledger.root / 'logs' / 'coordinator.log', 'a'), stderr=subprocess.STDOUT)
        for i in overdue:
            ledger.update(i['id'], 'escalated', 'tick', flagged_at=stamp())
        log('coordinator', ids=[i['id'] for i in overdue])


def render(ledger, t):
    items = ledger.items()
    by = {s: [i for i in items if i['state'] == s] for s in ('working', 'needs_user', 'awaiting_release', 'done')}
    today = [i for i in by['done'] if parse(i['updated_at']).date() == t.date()]
    lines = [f'# Board (updated {stamp(t)})', '',
             '| working | needs you | awaiting release | done today |', '| --- | --- | --- | --- |',
             f"| {len(by['working'])} | {len(by['needs_user'])} | {len(by['awaiting_release'])} | {len(today)} |", '']
    for state in ('needs_user', 'working', 'awaiting_release'):
        lines.append(f'## {state}')
        lines += [f"- `{i['id']}` {i['title']}" + (f" — {i.get('question')} (recommend: {i.get('recommendation')})"
                                                     if state == 'needs_user' else '') for i in by[state]] or ['- none']
        lines.append('')
    tmp = ledger.root / '.BOARD.md.tmp'
    tmp.write_text('\n'.join(lines), encoding='utf-8')
    os.replace(tmp, ledger.root / 'BOARD.md')
    pet = {'counts': {'lanes': len(by['working']) + len(by['needs_user']),
                      'live': sum(1 for i in by['working'] if i.get('worker') and alive(i['worker'])),
                      'working': len(by['working']), 'awaiting_release': len(by['awaiting_release']),
                      'done_today': len(today),
                      'must': sum(1 for i in by['needs_user'] if i.get('action', 'normal') in HARD_ACTIONS)},
           'decisions': [{'id': i['id'], 'question': i.get('question'), 'recommendation': i.get('recommendation'),
                          'hard': i.get('action', 'normal') in HARD_ACTIONS} for i in by['needs_user']],
           'updated_at': stamp(t)}
    tmp = ledger.root / '.pet.json.tmp'
    tmp.write_text(json.dumps(pet, ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(tmp, ledger.root / 'pet.json')


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--root', default='./ledger')
    ap.add_argument('--runners', default=str(HERE / 'runners.json'))
    args = ap.parse_args(argv)
    ledger = Ledger(args.root)
    runners = load_runners(args.runners)
    t = now()
    failed = []
    steps = [('auto_decide', lambda: auto_decide(ledger, runners, t)),
             ('dispatch_and_resume', lambda: dispatch_and_resume(ledger, runners, t)),
             ('flag_and_escalate', lambda: flag_and_escalate(ledger, runners, t)),
             ('sentinel', lambda: sentinel.run(ledger, t, record=True)),
             ('render', lambda: render(ledger, t))]
    for name, step in steps:
        try:
            step()
        except Exception:  # one broken step must not stop the round
            failed.append(name)
            log(name + '_failed', error=traceback.format_exc(limit=3))
    log('round_end', failed=failed)
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())

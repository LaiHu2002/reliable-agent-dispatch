#!/usr/bin/env python3
"""Sentinel: cheap, deterministic checks on the pipeline itself. Self-heal is what it produces.

Why a sentinel and not "let an AI patrol every hour":
  A worker deep in one ticket has a context full of precise local facts and loses the big
  picture. The sentinel is the opposite: it knows nothing about any ticket, only what
  "healthy" looks like for the pipeline. When it finds a concrete stuck point, it opens ONE
  self-heal ticket with the evidence, and the normal dispatch starts a clean-context worker
  to fix the root cause (usually a script). The system improves itself through its own loop.

Rules that keep it from becoming noise:
  - runs inside the same 2-minute tick, costs well under a second, prints nothing when healthy
  - no second dashboard: findings become ordinary tickets on the same ledger
  - de-duplicated by failure signature; same signature cools down for 6 hours after closing
  - at most 2 self-heal tickets open at once, so a broken pipeline cannot open a storm

Add your own checks to CHECKS. A check returns a list of findings:
  {'slug': 'short-name', 'sig': 'stable signature', 'title': 'one line', 'details': 'facts'}
"""
import hashlib
import json
import re
from datetime import timedelta
from pathlib import Path

from ledger import parse, stamp

FROZEN_TIMEOUT = timedelta(minutes=60)
TICK_FAIL_STREAK = 3
COOLDOWN = timedelta(hours=6)
MAX_OPEN = 2
PREFIX = 'self-heal-'
WATCH_LOGS = []  # e.g. [('merge-queue', '/path/to/merge_queue.log')]: uncaught tracebacks become findings

_NOISE = [re.compile(r'\b[0-9a-f]{7,40}\b', re.I),           # commit hashes
          re.compile(r'\bpid[=:\s]+\d+\b', re.I),             # process ids
          re.compile(r'\d{4}-\d{2}-\d{2}[T ][\d:.+\-Z]+')]     # timestamps


def signature(text):
    for pattern in _NOISE:
        text = pattern.sub('#', text)
    return re.sub(r'\s+', ' ', text).strip()[:200]


def check_release_frozen(ledger, t):
    """A release that was frozen but not published within an hour is stuck."""
    out = []
    for i in ledger.items():
        if i.get('kind') == 'release' and i.get('frozen_at') and not i.get('published_at') and i['state'] != 'done':
            age = t - parse(i['frozen_at'])
            if age >= FROZEN_TIMEOUT:
                out.append({'slug': 'release-frozen', 'sig': f"release-frozen:{i['id']}",
                            'title': f"Release {i['id']} frozen {int(age.total_seconds() // 60)} min, not published",
                            'details': f"Ticket: {ledger.path(i['id'])}\nFrozen at: {i['frozen_at']}"})
    return out


def check_tick_failures(ledger, t):
    """The tick itself failing the same step several rounds in a row."""
    log = ledger.root.parent / 'tick.log'
    if not log.exists():
        return []
    rounds = []
    for line in log.read_text(encoding='utf-8', errors='replace').splitlines()[-400:]:
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if rec.get('step') == 'round_end' and t - parse(rec['at']) <= timedelta(minutes=30):
            rounds.append(tuple(rec.get('failed') or ()))
    tail = rounds[-TICK_FAIL_STREAK:]
    if len(tail) == TICK_FAIL_STREAK and all(tail) and len(set(tail)) == 1:
        return [{'slug': 'tick-failing', 'sig': f'tick-failing:{",".join(tail[0])}',
                 'title': f'Tick step {",".join(tail[0])} failed {TICK_FAIL_STREAK} rounds in a row',
                 'details': f'See {log} (lines with step "{tail[0][0]}_failed").'}]
    return []


def check_watched_logs(ledger, t):
    out = []
    for name, path in WATCH_LOGS:
        p = Path(path)
        if not p.exists() or t.timestamp() - p.stat().st_mtime > 1800:
            continue
        text = p.read_text(encoding='utf-8', errors='replace')[-16384:]
        if 'Traceback' in text:
            last = text[text.rfind('Traceback'):].strip().splitlines()[-1]
            out.append({'slug': name, 'sig': f'{name}:{signature(last)}',
                        'title': f'{name}: uncaught error', 'details': f'{p}\n\n{last}'})
    return out


CHECKS = [check_release_frozen, check_tick_failures, check_watched_logs]


def open_self_heal(ledger, findings, t):
    items = ledger.items()
    heal = [i for i in items if i['id'].startswith(PREFIX)]
    open_sigs = {i.get('sig') for i in heal if i['state'] != 'done'}
    cooling = {i.get('sig') for i in heal if i['state'] == 'done' and t - parse(i['updated_at']) < COOLDOWN}
    open_count = sum(1 for i in heal if i['state'] != 'done')
    created = []
    for f in findings:
        if f['sig'] in open_sigs or f['sig'] in cooling or open_count >= MAX_OPEN:
            continue
        item_id = f"{PREFIX}{f['slug']}-{hashlib.sha256(f['sig'].encode()).hexdigest()[:6]}"
        capsule = ledger.root / 'capsules' / f'{item_id}.md'
        capsule.parent.mkdir(exist_ok=True)
        capsule.write_text(
            f"# Self-heal: {f['title']}\n\nSignature: `{f['sig']}`\nFound at: {stamp(t)}\n\n## Facts\n{f['details']}\n\n"
            "## Boundaries\n1. Fix only the direct root cause. No refactors, no new gates, no second dashboard.\n"
            "2. Add or update the direct unit test and make it pass.\n"
            "3. Check that the next tick round is healthy, then set this ticket to done with a one-line receipt.\n",
            encoding='utf-8')
        ledger.create(item_id, f['title'], runner='codex', capsule=str(capsule), source='sentinel', kind='internal')
        ledger.update(item_id, 'sentinel_opened', 'sentinel', sig=f['sig'])
        open_sigs.add(f['sig'])
        open_count += 1
        created.append(item_id)
    return created


def run(ledger, t, record=False):
    findings = [f for check in CHECKS for f in check(ledger, t)]
    if record and findings:
        open_self_heal(ledger, findings, t)
    return findings

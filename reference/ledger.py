#!/usr/bin/env python3
"""File ledger: one JSON file per ticket. The single source of truth for the loop.

Four states only:
  working           someone is (or should be) on it
  needs_user        a decision is waiting; ordinary ones auto-resolve on the recommendation
  awaiting_release  fixed and verified, waiting for the next release
  done              finished (released, answered, not doing, or merged into another ticket)

Locking rule (learned the hard way): read and compute OUTSIDE the lock, hold the
write lock only for the few milliseconds it takes to write, and re-read the file
inside the lock before writing (optimistic concurrency). Never hold a lock across
slow work such as scanning disks, calling git, SSH or rendering a dashboard.
"""
import fcntl
import json
import os
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

STATES = ('working', 'needs_user', 'awaiting_release', 'done')
# Decisions that must never be auto-approved. Everything else follows the recommendation.
HARD_ACTIONS = ('cloud_deploy', 'customer_data', 'public_data', 'permanent_delete',
                'credentials', 'permission', 'machine_power_off')


def now():
    return datetime.now(timezone.utc).astimezone()


def stamp(dt=None):
    return (dt or now()).isoformat(timespec='seconds')


def parse(ts):
    return datetime.fromisoformat(ts)


class Ledger:
    def __init__(self, root):
        self.root = Path(root)
        self.items_dir = self.root / 'items'
        self.items_dir.mkdir(parents=True, exist_ok=True)
        self.lock_path = self.root / '.lock'

    # ---- reads: never take the lock -------------------------------------
    def path(self, item_id):
        return self.items_dir / f'{item_id}.json'

    def get(self, item_id):
        p = self.path(item_id)
        return json.loads(p.read_text(encoding='utf-8')) if p.exists() else None

    def items(self):
        out = []
        for p in sorted(self.items_dir.glob('*.json')):
            try:
                out.append(json.loads(p.read_text(encoding='utf-8')))
            except (OSError, ValueError):
                continue  # a half-written or broken file skips that one ticket only
        return out

    # ---- writes: short lock, re-read inside ------------------------------
    @contextmanager
    def write_lock(self):
        with open(self.lock_path, 'a') as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fh, fcntl.LOCK_UN)

    def _write(self, item):
        fd, tmp = tempfile.mkstemp(dir=self.items_dir, prefix='.tmp-')
        with os.fdopen(fd, 'w', encoding='utf-8') as fh:
            json.dump(item, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, self.path(item['id']))

    def create(self, item_id, title, *, runner='codex', capsule='', source='', kind='feedback'):
        with self.write_lock():
            if self.path(item_id).exists():
                return self.get(item_id)
            item = {'id': item_id, 'title': title, 'kind': kind, 'state': 'working',
                    'runner': runner, 'capsule': capsule, 'source': source, 'worker': '',
                    'created_at': stamp(), 'updated_at': stamp(), 'history': []}
            item['history'].append({'at': stamp(), 'event': 'created', 'state': 'working'})
            self._write(item)
            return item

    def update(self, item_id, event, actor, **fields):
        """Re-read the newest copy under the lock, apply fields, write. If someone else
        already closed the ticket, keep it closed instead of overwriting their result."""
        with self.write_lock():
            item = self.get(item_id)
            if item is None:
                return None
            if item['state'] == 'done' and fields.get('state') not in (None, 'done') and event != 'reopen':
                return item
            item.update(fields)
            item['updated_at'] = stamp()
            item['history'].append({'at': stamp(), 'event': event, 'actor': actor,
                                    'state': item['state'],
                                    **({'detail': fields['detail']} if 'detail' in fields else {})})
            self._write(item)
            return item

    def ask(self, item_id, question, recommendation, action='normal'):
        """Put a decision on the ticket. `action` in HARD_ACTIONS waits for a real answer."""
        return self.update(item_id, 'ask', 'worker', state='needs_user',
                           question=question, recommendation=recommendation,
                           action=action, asked_at=stamp())


if __name__ == '__main__':
    import argparse
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--root', default='./ledger')
    sub = ap.add_subparsers(dest='cmd', required=True)
    c = sub.add_parser('create'); c.add_argument('id'); c.add_argument('title')
    c.add_argument('--runner', default='codex'); c.add_argument('--capsule', default='')
    s = sub.add_parser('set'); s.add_argument('id'); s.add_argument('state', choices=STATES)
    s.add_argument('--detail', default='')
    a = sub.add_parser('ask'); a.add_argument('id'); a.add_argument('question')
    a.add_argument('--recommend', required=True); a.add_argument('--action', default='normal')
    sub.add_parser('list')
    args = ap.parse_args()
    L = Ledger(args.root)
    if args.cmd == 'create':
        print(json.dumps(L.create(args.id, args.title, runner=args.runner, capsule=args.capsule), ensure_ascii=False))
    elif args.cmd == 'set':
        print(json.dumps(L.update(args.id, 'set', 'cli', state=args.state, detail=args.detail), ensure_ascii=False))
    elif args.cmd == 'ask':
        print(json.dumps(L.ask(args.id, args.question, args.recommend, args.action), ensure_ascii=False))
    else:
        for i in L.items():
            print(f"{i['state']:<17} {i['id']:<32} {i['title']}")

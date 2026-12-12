#!/usr/bin/env python3
"""Slow-loop Process RSI: hourly clean-context read-only heterogeneous patrol template.

Zero third-party dependencies (Python 3.10+ stdlib only).

Runs outside your main task board (consumes no worker slot), disables subagent fanout,
and uses a read-only sandbox so a strong model (e.g. `gpt-6.3-astra`) audits:
  1. Systemic stalls, deadlocks, and recurring cross-machine friction missed by fast scripts.
  2. Anti-confounder router stats (`astra_router.py stats`), separating upstream model
     degradation from single-bucket scoring gaps.

Usage:
  # Preview the generated audit prompt without calling any model CLI:
  python3 astra_patrol.example.py --workdir . --router-log ./router.jsonl --events ./events.jsonl --dry-run

  # Run hourly via cron / launchd (skips cleanly if state digest is unchanged):
  0 * * * * cd /path/to/reference && python3 astra_patrol.example.py --workdir /path/to/repo --router-log ./router.jsonl --items-dir ./ledger/items --if-changed
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import fcntl
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import astra_router  # noqa: E402

DEFAULT_MODEL = "gpt-6.3-astra"
DEFAULT_EFFORT = "high"
DEFAULT_TIMEOUT = 900


def tail_lines(path: Path | None, n: int) -> str:
    if path is None or not path.is_file():
        return "(no patrol log provided)"
    lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    return "\n".join(lines[-n:])


def recent_git_commits(repo: Path | None, n: int = 8) -> str:
    if repo is None or not (repo / ".git").exists():
        return "(git repo unavailable)"
    try:
        return subprocess.check_output(
            ["git", "-C", str(repo), "log", f"-n{n}", "--oneline"],
            text=True,
            timeout=10,
        ).strip()
    except Exception as exc:
        return f"(git log error: {exc})"


def build_patrol_prompt(
    *,
    snapshot_text: str,
    router_stats_json: str,
    recent_commits: str,
    patrol_log_tail: str,
) -> str:
    return f"""You are the hourly clean-context read-only heterogeneous patrol auditor.
You operate outside the active worker board: do not modify files or spawn subagents.
Your job is to catch systemic stalls, deadlocks, silent loops, and scheduler regressions
that fast deterministic scripts and short-cycle monitors missed, and to perform slow-loop
RSI evaluation on the difficulty router.

### Current Compact System Snapshot
```json
{snapshot_text}
```

### Rolling 24h Difficulty Router Stats (infra flakes already stripped)
```json
{router_stats_json}
```

### Recent Scheduler / Tooling Commits
```
{recent_commits}
```

### Recent Patrol Log Tail
```markdown
{patrol_log_tail}
```

### Audit Rules (Verify Primary Sources — Never Guess)
1. Inspect task histories and scheduler scripts read-only before reporting any issue.
2. Never propose speculative extra gates, defensive wrappers, or broad exception catches.
   Report only verified root causes causing real stalls, wasted cycles, or wrong routing.
3. Slow-loop Router RSI Rules (anti-confounder & anti-overfitting):
   - Count ONLY model capability rework (review rejections, E2E failures, genuine reopens).
     NEVER blame the model for SSH/CI/429/503/timeout/disk/runner flakes.
   - If `standard_degradation_suspected=true` (>=2 standard buckets >40% capability rework),
     classify as suspected upstream model/prompt degradation: recommend ONLY a temporary
     threshold adjustment, NEVER permanent weight edits.
   - Recommend permanent scoring rule adjustments ONLY when a single bucket accumulates
     >=3 independent capability-rework tasks (`rule_gap_candidates`), OR when the strong model
     fails to beat the standard model across >=5 independent parent task families
     (`strong_demotion_candidates`). Otherwise state: "Insufficient sample; keep weights."
4. Output at most Top 5 verified findings (or "No new systemic defects in this round").
   For each finding, include:
   - Exact location (`file:line` or `task_id` + primary-source evidence)
   - Why fast deterministic checks missed it
   - Minimal safe fix (<=30 lines, reversible, zero unnecessary guards)
   - Expected impact (unblocked tasks / saved turns)
"""


def compute_digest(snapshot_text: str, router_stats_json: str, commits: str) -> str:
    payload = f"{snapshot_text}\n|\n{router_stats_json}\n|\n{commits}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:16]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Hourly clean-context read-only heterogeneous patrol.")
    ap.add_argument("--workdir", type=Path, default=Path.cwd(), help="Repository / workspace root to audit read-only")
    ap.add_argument("--state-dir", type=Path, default=Path("./patrol-state"), help="Directory for reports, lock, and digest")
    ap.add_argument("--snapshot", type=Path, default=None, help="Optional compact JSON snapshot file")
    ap.add_argument("--router-log", type=Path, default=None, help="Routing decision JSONL log")
    ap.add_argument("--events", type=Path, default=None, help="Universal TaskEvent JSONL file")
    ap.add_argument("--items-dir", type=Path, default=None, help="Optional ledger items/*.json directory")
    ap.add_argument("--rules", type=Path, default=None, help="Optional router_rules JSON file")
    ap.add_argument("--patrol-log", type=Path, default=None, help="Optional previous patrol log markdown file")
    ap.add_argument("--hours", type=int, default=24, help="Rolling stats window in hours")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--effort", default=DEFAULT_EFFORT, choices=["medium", "high", "xhigh"])
    ap.add_argument("--cli-bin", default="codex", help="CLI executable name or path (default: codex)")
    ap.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT)
    ap.add_argument("--if-changed", action="store_true", help="Exit 3 if input digest is unchanged since last run")
    ap.add_argument("--dry-run", action="store_true", help="Print generated prompt + digest and exit without calling CLI")
    args = ap.parse_args(argv)

    args.state_dir.mkdir(parents=True, exist_ok=True)
    lock_file = args.state_dir / ".patrol.lock"
    hash_file = args.state_dir / ".patrol-last-hash"
    latest_out = args.state_dir / "PATROL-LATEST.md"

    with lock_file.open("w", encoding="utf-8") as lf:
        try:
            fcntl.flock(lf, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("PATROL_ALREADY_RUNNING")
            return 4

        snapshot_text = (
            args.snapshot.read_text(encoding="utf-8", errors="ignore").strip()
            if args.snapshot and args.snapshot.is_file()
            else "{}"
        )
        if args.router_log and args.router_log.is_file():
            stats_obj = astra_router.compute_stats(
                args.router_log,
                items_dir=args.items_dir,
                events_path=args.events,
                rules=astra_router.load_rules(args.rules),
                hours=args.hours,
            )
            router_stats_json = json.dumps(stats_obj, ensure_ascii=False, indent=2)
        else:
            router_stats_json = "{}"

        commits = recent_git_commits(args.workdir, 8)
        log_tail = tail_lines(args.patrol_log, 55)
        digest = compute_digest(snapshot_text, router_stats_json, commits)

        if args.if_changed and hash_file.is_file() and hash_file.read_text(encoding="utf-8").strip() == digest:
            print("PATROL_UNCHANGED")
            return 3

        prompt = build_patrol_prompt(
            snapshot_text=snapshot_text,
            router_stats_json=router_stats_json,
            recent_commits=commits,
            patrol_log_tail=log_tail,
        )

        if args.dry_run:
            print(json.dumps({"dry_run": True, "model": args.model, "digest": digest, "prompt_chars": len(prompt)}, ensure_ascii=False))
            return 0

        cli_path = shutil.which(args.cli_bin)
        if not cli_path:
            print(f"ERROR: CLI binary not found in PATH: {args.cli_bin}", file=sys.stderr)
            return 2

        stamp = datetime.now(timezone.utc).astimezone().strftime("%Y%m%d-%H%M%S")
        out_path = args.state_dir / f"patrol-{stamp}.md"
        cmd = [
            cli_path,
            "exec",
            "-m", args.model,
            "-c", f"model_reasoning_effort={args.effort}",
            "-c", "agents.enabled=false",
            "-s", "read-only",
            "--skip-git-repo-check",
            "-C", str(args.workdir),
            "-o", str(out_path),
            "-",
        ]
        started = time.monotonic()
        try:
            proc = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=args.timeout)
        except subprocess.TimeoutExpired:
            print(f"ERROR: patrol timed out after {args.timeout}s", file=sys.stderr)
            return 124

        elapsed = round(time.monotonic() - started, 1)
        if proc.returncode != 0 or not out_path.is_file():
            err_tail = (proc.stderr or proc.stdout or "")[-600:]
            print(f"ERROR: patrol rc={proc.returncode} elapsed={elapsed}s stderr={err_tail}", file=sys.stderr)
            return proc.returncode or 1

        content = out_path.read_text(encoding="utf-8", errors="ignore").strip()
        ts = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
        header = f"<!-- model={args.model} effort={args.effort} elapsed={elapsed}s digest={digest} at={ts} -->\n\n"
        latest_out.write_text(header + content + "\n", encoding="utf-8")
        hash_file.write_text(digest + "\n", encoding="utf-8")
        print(json.dumps({"ok": True, "model": args.model, "elapsed_s": elapsed, "out": str(out_path), "latest": str(latest_out)}, ensure_ascii=False))
        return 0


if __name__ == "__main__":
    raise SystemExit(main())

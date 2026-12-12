# Astra Router & Slow-Loop Patrol (Zero-Dependency Reference)

A standalone, zero-third-party-dependency (Python 3.10+ stdlib only) implementation of the **three-stage difficulty router**, **anti-confounder attribution engine**, **fast-loop quota circuit breaker**, and **slow-loop read-only patrol template** described in [docs/maximize-astra.md](../docs/maximize-astra.md).

## Files

| File | Purpose |
| --- | --- |
| `astra_router.py` | Three-stage difficulty scorer (`score`), model router (`route`), anti-confounder rolling stats (`stats`), and fast-loop quota guard (`quota-guard`). |
| `router_rules.example.json` | Decoupled rule & regex configuration (default generic software-engineering rules: CI/build/cleanup/review deductions + backend/frontend/db/infra/e2e cross-stack bonuses). |
| `astra_patrol.example.py` | Hourly clean-context read-only heterogeneous patrol template (Process RSI slow loop) with `fcntl` lock and SHA-256 `--if-changed` gate. |
| `test_astra_router.py` | Full `unittest` suite covering scoring, dynamic escalation, quota guard, anti-confounder attribution edge cases, CLI, and patrol dry-run. |

## Quick Start

```bash
cd reference

# Run all unit tests
python3 -m unittest test_astra_router.py -v

# 1. Score a task and inspect matched rules
python3 astra_router.py --rules router_rules.example.json score \
  --id fullstack-orders-writes \
  --title "Rust API + React UI + SQL full E2E" \
  --priority p0

# 2. Route a task and append to a JSONL routing log
python3 astra_router.py --rules router_rules.example.json route \
  --id fullstack-orders-writes \
  --title "Rust API + React UI + SQL full E2E" \
  --priority p0 --host runner-1 --log ./router.jsonl

# 3. Compute 24h anti-confounder stats from a universal TaskEvent JSONL stream
python3 astra_router.py --rules router_rules.example.json stats \
  --log ./router.jsonl --events ./events.jsonl --hours 24

# Or directly against reliable-agent-dispatch's file ledger (items/*.json):
python3 astra_router.py --rules router_rules.example.json stats \
  --log ./router.jsonl --items-dir ./ledger/items --hours 24

# 4. Fast-loop quota circuit breaker (adjusts threshold reversibly, never mutates weights)
python3 astra_router.py quota-guard --current-threshold 80 --burn-ratio 1.40

# 5. Preview slow-loop hourly read-only patrol prompt (dry-run)
python3 astra_patrol.example.py --workdir .. --dry-run
```

## Universal `TaskEvent` JSONL Schema

Each line in `events.jsonl` is a JSON object:

```json
{"at": "2026-12-12T06:01:00+00:00", "task_id": "fullstack-orders-writes", "event": "worker_set", "worker": "worker-1", "detail": "worker-1"}
{"at": "2026-12-12T06:15:00+00:00", "task_id": "fullstack-orders-writes", "event": "note", "detail": "Full E2E passed on first attempt"}
{"at": "2026-12-12T06:20:00+00:00", "task_id": "fullstack-orders-writes", "event": "state", "state": "done"}
```

Supported event kinds: `worker_set`, `note`, `result`, `review`, `reopened`, `state`, `settled`, `done`, `awaiting_release`, `cancelled`. Optional fields: `actor`, `parent`, `result_type`.

MIT licensed.

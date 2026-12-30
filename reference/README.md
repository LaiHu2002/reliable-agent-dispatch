# Reference implementation / 参考实现

A small, runnable version of the loop described in the articles. It is not the production code; it is the same shape with everything project-specific removed, so you can start from something that already runs instead of building from zero.

文章里讲的那个循环的最小可运行版。不是生产代码，而是去掉项目细节后的同一套骨架：拿去就能跑，再按自己的项目改。

```
input (chat / in-app feedback / your own ideas)
   │  ledger.py create
   ▼
ledger/items/*.json   ── four states: working · needs_user · awaiting_release · done
   ▲          │
   │          │  every 2 minutes
   │          ▼
   │      tick.py  (a script, no AI)
   │        1. auto-decide   ordinary decisions follow the recommendation after 3 min
   │        2. dispatch      new ticket → fresh worker session (codex / gemini / claude)
   │        3. resume        dead or quiet worker → wake the SAME owner
   │        4. flag          quiet 15 min → flag; flagged 30 min → wake the coordinator
   │        5. sentinel      pipeline checks → self-heal tickets on the same ledger
   │        6. render        BOARD.md for you, pet.json for the desktop pet
   │
   └── workers write back: progress, ask (with a recommendation), awaiting_release, done
```

| File | What it is |
| --- | --- |
| `ledger.py` | One JSON file per ticket. Reads never lock; writes hold the lock only for the write and re-read first (optimistic concurrency). |
| `tick.py` | The 2-minute driver. Each step is isolated: one failing step is logged and the round continues. |
| `sentinel.py` | Cheap deterministic checks on the pipeline itself. A finding becomes one de-duplicated self-heal ticket, fixed by a clean-context worker. |
| `runners.example.json` | How to start a worker for each model CLI. Copy to `runners.json` and adapt. |
| `pet/Pet.swift` | macOS desktop pet: a floating pill with lanes / running / decisions; click to expand. Reads `pet.json`. |
| `pet/demo/pet.json` | Sample data, so you can see the pet before wiring anything. |
| `astra_router.py` | **v7**: Zero-dependency 3-stage difficulty router, anti-confounder attribution stats (`score` / `route` / `stats`), and fast-loop quota guard (`quota-guard`). See [ASTRA-ROUTER.md](ASTRA-ROUTER.md). |
| `router_rules.example.json` | **v7**: Externalized generic software-engineering rules for `astra_router.py`. |
| `astra_patrol.example.py` | **v7**: Hourly clean-context read-only heterogeneous patrol template (Process RSI slow loop). |
| `test_astra_router.py` | **v7**: Full `unittest` suite for scoring, escalation, quota guard, and anti-confounder attribution. |
| `nomad_gha_jit_dispatcher.py` | **v8**: NAT-friendly Ephemeral JIT GitHub Actions Runner dispatcher for HashiCorp Nomad (ETag `304` zero-quota polling + official `generate-jitconfig` + orphan cleanup). See [COMPOSABLE-STACK.md](COMPOSABLE-STACK.md). |
| `nomad_gha_routes.example.json` | **v8**: Declarative JSON routing rules from GHA runner labels to Nomad parameterized batch jobs. |
| `test_nomad_gha_jit_dispatcher.py` | **v8**: Full `unittest` suite for ETag caching, runner reuse, Nomad deduplication, canary filter, and failure rollback. |
| `merge_ordering.py` | **v8**: Large-change-first evergreen merge queue sorter (`user_named -> priority -> effective_product_lines DESC -> state_since ASC`) excluding lockfiles, docs, images, and tests. |
| `test_merge_ordering.py` | **v8**: Full `unittest` suite for product path filtering and ordering invariants. |
| `setup_mergiraf.sh` | **v8**: One-command script to register `mergiraf` syntax-aware Git merge into `.git/info/attributes` for high-frequency multi-agent rebasing. |

## Try it in five minutes / 五分钟试跑

```bash
cd reference
cp runners.example.json runners.json      # edit the workdir and commands for your CLIs
python3 ledger.py --root ./ledger create fix-login "Login page shows a blank screen on Windows"
python3 tick.py --root ./ledger           # dispatches a worker; run it again to see resume / auto-decide
python3 ledger.py --root ./ledger list

# desktop pet (macOS)
cd pet && swiftc -O Pet.swift -o Pet -framework AppKit -framework WebKit
./Pet ./demo                              # sample data
./Pet ../ledger                           # your real ledger
```

Schedule the tick every 2 minutes with cron or launchd:

```
*/2 * * * * cd /path/to/reference && python3 tick.py --root ./ledger >> tick.log 2>&1
```

## What to change first / 先改哪里

1. `runners.json`: the command that starts a worker for each model. In my setup GPT-6.2 Sol (Codex) does most tickets, Gemini Neon does UI and whole-chain performance reading, and a clean-context GPT session reviews for over-blocking before anything becomes `awaiting_release`.
2. `HARD_ACTIONS` in `ledger.py`: the few decisions that must wait for a real human answer. Keep this list short. Everything else should follow the recommendation, because a stalled factory costs more than an occasional wrong call that you simply do not merge.
3. `CHECKS` in `sentinel.py`: add checks for whatever in your pipeline can get stuck silently (a release frozen too long, a merge queue holding a lock, the tick failing repeatedly).

## What is deliberately not here / 故意没放的

- Release, merge queue and build machines: those depend on your stack. The sentinel shows how to watch them.
- Any lock held across slow work. If you add a step, do the slow part outside `write_lock()`.
- A second dashboard. Everything, including self-heal, is a ticket on the same ledger.

MIT licensed, like the rest of this repository.

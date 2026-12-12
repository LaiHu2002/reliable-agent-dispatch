# Astra 6.3 Is Too Good to Waste: How to Squeeze Maximum Output from Minimum Tokens

![Astra 6.3 Is Too Good to Waste](../images/maximize-astra/cover-x-en.png)

When teams get access to a frontier coding model, almost everyone falls into one of two traps:

Either they flip their entire fleet over and burn a week of quota in two days—or they hoard it for manual chat tabs while the unattended overnight agents doing the real shipping keep thrashing on a weaker model.

We wired **GPT-6.3 Astra** into an unattended 24/7 multi-agent coding cluster. No prompt alchemy—just a four-layer engineering framework distilled from **4 concurrent machines, 9 hours unattended, and 46,869 turns of full token logs**, shipped with a **zero-dependency open-source Python router** you can drop into any repo today.

---

## 1. The Hard Math: Why You Can't Route Everything to Astra—or Trust Static Prompt Classifiers

Start with measured ledger numbers.

Regressing real account quota burn against all 46,869 logged turns (`R² = 0.962–0.971`) gave a sharp baseline:

- **Per equal token, GPT-6.3 Astra consumes roughly `2.8–3.5×` the quota of GPT-6.2 Sol (midpoint `~3.1×`).**

Putting every concurrent coding agent on Astra blows through subscription limits fast.

Yet when you inspect where fleet tokens actually go, a massive asymmetry jumps out: **more than 80% of token volume is burned on mechanical chores**—running builds, single-step smoke checks, provisioning runners, cleaning workspaces, and routine single-pass lint/review tickets. Throwing a `3.1×` frontier model at CI plumbing buys almost nothing.

True frontier reasoning is only needed on the hardest slice: cross-stack write paths, core architecture/migration tracks, full end-to-end verification, and gnarly tickets where the standard model is already stuck.

Routing only the hardest **~30%** of tasks to Astra while keeping routine/mechanical work on Sol yielded a lopsided return:

![Figure 1: Spend ~11% of quota, cut hardest-track rework to 1/3](../images/maximize-astra/fig1-roi-en.png)

In one line: **spending ~11% of total quota (just 8.2% of team equivalent tokens) pushed one-shot pass rate on our hardest tracks to 99.0% (vs. 97.3% standard), cut capability rework to one-third (0.9% vs. 2.7%), and reduced average turns per task by 29% (3.51 vs. 4.94).**

Why don't popular static prompt classifiers (like single-shot RouteLLM-style routers) solve this in real codebases?

Because **half of a software task's real difficulty is invisible before execution starts**. Two one-line bug tickets look identical at intake; one is a 3-line CSS fix, while the other uncovers a concurrency race inside a persistence state machine. Once a static router guesses wrong at the door, the standard model spirals into a 15-turn thrash loop.

A production coding router needs **static deductions + cross-stack priors + live dynamic escalation + anti-confounder attribution**.

---

## 2. Three-Stage Difficulty Scoring + Dynamic Escalation

Instead of training an opaque classifier, we use a transparent, auditable **0–100 three-stage scorer** (base score `20`, default strong-model gate `80`, all regexes and weights externalized in JSON):

![Figure 2: Three-stage 0–100 scoring and dynamic auto-escalation](../images/maximize-astra/fig2-router-en.png)

### Stage 1: Static Deductions (Lock Mechanical Chores Off Strong Quota)

The first job of a router isn't finding hard tasks—it's **stopping waste**:

- Ops / disk / workspace cleanup tickets (`-40`)
- Pure CI build / packaging / runner-seat suborders (`-40`)
- Derived helper / fixture / supply suborders (`-25`)
- Single-step smoke / verify / healthcheck suborders (`-20`)
- Single-pass review / lint suborders (`-15`)

One subtle trap we hit early: **derived suborders must never inherit parent master bonuses.** A "Windows CI build" child spawned from a brutal fullstack ticket still carries its parent's keywords in its ID. Our scorer flags `is_suborder=True` and suppresses Stage 2 master archetype bonuses so Astra never babysits a build runner.

### Stage 2: Structural Complexity & Cross-Stack Priors

- **Master archetypes**: fullstack write pipelines (`+45`), full E2E masters (`+40`), core engine/architecture/migration tracks (`+30`).
- **High-complexity signals**: cross-stack refactors, deadlocks, state machines, serialization round-trips, dual-baseline regressions (`+15`).
- **Cross-stack domain spread**: automatic scan across `backend`, `frontend`, `db`, `infra`, and `e2e`—touching **2 domains** adds `+10`, **3+ domains** adds `+20`.
- **P0 / explicit human escalation**: `+15`.

### Stage 3: Live Dynamic Escalation (Universal—Zero Domain Config Required)

Even if you customize zero domain keywords, Stage 3 alone pays for the entire router.

Before every dispatch or resume, the router scans the task's `TaskEvent` history:

- **Reopened (`reopened`)**: `+25` each (capped at `+50`)
- **Repeated review rejections (`≥ 2×`)**: `+15` each (capped at `+40`)
- **Worker replacements**: `2×` adds `+15`, `≥ 3×` adds `+25`
- **Multi-turn struggle**: `≥ 8` turns adds `+15`, `≥ 14` turns adds `+25`

Routine bugs start cheap on the standard model. The moment a ticket gets bounced, reopened, or starts thrashing, its score crosses `80` and the next resume seamlessly promotes it to Astra to break the deadlock in one shot.

---

## 3. The Real Moat: Anti-Confounder Attribution

Writing scoring weights is the easy half. The hard part is **knowing whether your routing rules actually improved outcomes—without overfitting to production noise**.

Most self-tuning routing loops poison themselves by treating raw failures or reopens as "model failures." In a live cluster, naive metrics lie constantly:

- Cloud 503s, rate limits, SSH drops, or a full CI disk spike errors on the standard model → a naive router thinks the standard model degraded and dumps everything onto Astra, torching quota.
- A proxy build suborder compiles an upstream pre-existing commit SHA, and a code-review bot rejects that upstream commit → naive stats blame the builder's model.
- A test note says *"19/20 passed; **if it still reproduces**, fix in follow-up; **no regression failure**"* → a sloppy regex flags both "still reproduces" and "regression failure" as rework.
- One parent feature spawns 5 child suborders → naive stats treat them as 5 independent samples and falsely demote the strong model.

Every rule in `astra_router.py stats` exists because real logs burned us until we fixed it:

1. **Separate capability rework from infra flakes**: SSH drops, 429/502/503, timeouts, OOM, disk full, and unavailable runners go into `infra_flake_only_items`, never capability rework.
2. **Same-host baseline cancellation (while preserving formal reviews)**: if the fixed baseline reproduces the exact same test failure on the same host, test-note rework cancels out—yet independent formal code-review rejections stay counted.
3. **Exclude undispatched empty tickets & cancelled (`not_doing`) work**: routed entries that never assigned a worker or were cancelled never distort the settled denominator.
4. **Don't blame proxy SHA builders for upstream code**: when a build/verify suborder embeds a fixed commit SHA in its ID, source-code review bounces referencing that SHA aren't attributed to the builder.
5. **Strip workflow / internal-supply reopens**: administrative or artifact-supply reopens don't count as model failures.
6. **Guard conditional & negated phrasing**: negative lookbehinds prevent *"if still reproduces"* or *"no regression failure"* from misfiring, while still counting formal review notes posted during `working` state.
7. **Parent-family deduplication + explicit unattributed bounces**: child suborders collapse to independent parent families (`settled_families`), and review bounces on pre-router legacy tickets are explicitly surfaced in `unattributed_review_bounces` instead of silently dropped to fake a 100% pass rate.

---

## 4. Dual-Loop Process RSI: Self-Improvement Without Drift

Once attribution is clean, you unlock the highest-leverage use of Astra—not just writing application code, but running **Process RSI (Recursive Self-Improvement)** over the entire agent factory.

We split control into a **Fast Loop** and a **Slow Loop** with strict boundaries:

![Figure 3: Anti-confounder attribution and dual-loop Process RSI](../images/maximize-astra/fig3-rsi-en.png)

### Fast Loop: Deterministic Quota Circuit Breaker (Zero AI)

The fast loop watches one number: `burn_ratio = actual_burn_rate / target_burn_rate`.

- Over budget (`≥ 1.15×` / `≥ 1.35×`): reversibly bumps the routing threshold (`80 → 85 → 90`) to protect quota immediately.
- Under budget (`≤ 0.85×`): steps the threshold back down.
- **Hard invariant**: the fast loop **never mutates permanent scoring weights** (`weights_mutated=false`). A transient traffic spike can never corrupt long-term routing logic.

### Slow Loop: Hourly Clean-Context Read-Only Astra Patrol

Long-running coordinator chats go nose-blind after hundreds of thousands of tokens—they stop noticing loops they've stared at all day.

Instead, a cron job runs a **completely separate, fresh-context, read-only (`-s read-only`) Astra auditor** outside the task board every hour (`agents.enabled=false`, `fcntl` lock, SHA-256 `--if-changed` gate). It consumes zero worker slots and edits zero files, inspecting only a compact snapshot, recent scheduler commits, and 24h anti-confounder router stats.

Two anti-overfitting guardrails govern its recommendations:

- **Upstream model drift vs. single-bucket gap**: if `≥ 2` standard-model buckets simultaneously exceed `40%` capability rework (`standard_degradation_suspected=true`), treat it as upstream model/prompt drift—recommend only a temporary threshold tweak, **never permanent weight edits**.
- **Strict sample floors**: propose a rule-gap upgrade only when one bucket hits `≥ 3` capability-rework items while baseline stays healthy; propose demoting the strong model only after `≥ 5` independent parent families fail to beat `≥ 3` standard-model families.

**Result across 9 consecutive unattended overnight rounds:**

- **44 verified systemic bugs caught with 0 hallucinations** (every single one backed by exact `file:line` primary-source evidence—deadlocks, stale state transitions, cross-machine friction, and rule regressions).
- Even better: across 5 consecutive rounds, **the read-only Astra patrol caught and corrected blind spots inside the router's own stats script**—the undispatched denominator bug, conditional-phrase misfires, proxy SHA misattribution, unattributed legacy bounces, and parent-family inflation described in Section 3 were all discovered by the slow loop auditing its own telemetry.

Using your strongest model for a few cents an hour in a clean read-only sandbox to audit the entire fleet's scheduler and metrics—that is how you maximize Astra with minimum tokens.

---

## 5. Drop-In Open-Source Module (Zero Dependencies)

We scrubbed every project-specific keyword, decoupled all rules into JSON, and shipped the complete zero-dependency Python 3.10+ module in our public repo:

https://github.com/LaiHu2002/reliable-agent-dispatch

Inside `reference/`:

- `reference/astra_router.py`: 3-stage scorer, router, anti-confounder stats engine (works with both universal `TaskEvent` JSONL and `ledger` `items/*.json`), and fast-loop `quota-guard` CLI.
- `reference/router_rules.example.json`: generic software-engineering ruleset (CI/build/cleanup/review deductions + `backend/frontend/db/infra/e2e` cross-stack bonuses).
- `reference/astra_patrol.example.py`: hourly clean-context read-only patrol template with `fcntl` locking, `--if-changed` digest gate, and `--dry-run`.
- `reference/test_astra_router.py`: full `unittest` suite covering every scoring rule and anti-confounder edge case.

Run it locally in four commands:

```bash
# 1. Score a task and inspect every matched rule
python3 reference/astra_router.py --rules reference/router_rules.example.json score \
  --id fullstack-orders-writes --title "Rust API + React UI + SQL full E2E" --priority p0

# 2. Route a task and append to a JSONL decision log
python3 reference/astra_router.py --rules reference/router_rules.example.json route \
  --id fullstack-orders-writes --title "Rust API + React UI + SQL full E2E" \
  --priority p0 --log ./router.jsonl

# 3. Run 24h anti-confounder attribution stats
python3 reference/astra_router.py --rules reference/router_rules.example.json stats \
  --log ./router.jsonl --events ./events.jsonl --hours 24

# 4. Fast-loop quota circuit breaker (reversible threshold only)
python3 reference/astra_router.py quota-guard --current-threshold 80 --burn-ratio 1.40
```

This router is one pluggable module inside **`reliable-agent-dispatch`**—our open-source blueprint for running dozens of coding agents on a real production repository (2-minute deterministic dispatch loop, optimistic-lock file ledger, sentinel & watchdog, and heterogeneous slow-loop self-healing).

Star the repo, try the router on your own task logs, or open an issue to swap routing heuristics:

https://github.com/LaiHu2002/reliable-agent-dispatch

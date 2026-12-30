# Eighth Version: Stop Rebuilding Infrastructure — Composing a Production AI Factory from Open-Source Blocks

> **Period**: 2026-12-05 to 2026-12-30  
> **Previous reading**: [Seventh Version: Astra 6.3 Difficulty Router & Dual-Loop RSI](maximize-astra.md) · [Sixth Version: The Bottleneck Moves to Shipping](release-bottleneck.md)  
> **Runnable reference code**: [reference/COMPOSABLE-STACK.md](../../reference/COMPOSABLE-STACK.md) (`nomad_gha_jit_dispatcher.py` + `merge_ordering.py` + full unit tests)

Through the first seven versions, we wrote almost every piece of orchestration ourselves: ledger, dispatcher, slot counters, merge scripts, and release glue. Once the factory scaled up, a new class of bottlenecks emerged: **too much engineering energy went into maintaining brittle homegrown Python/Shell scripts, while real delivery throughput got choked by starving long-lived feature branches, redundant pre-release reviews, and cross-client code duplication.**

Over three and a half weeks in December 2026, we pivoted hard: **stop copying industry concepts into homegrown scripts—compose battle-tested open-source building blocks directly, and pair them with large-change-first merging, review-driven targeted E2E, deterministic release trains, and architectural code ratchets.**

---

## 1. The December 5 Pivot: Compose Open Source First

Agents repeatedly said "following industry best practices for merge queues / caching / parallel tests" and then hand-wrote thousands of lines of fragile Python/Shell instead of installing the real tool.

On December 5 we enacted a hard rule: **before building any generic infrastructure or commodity algorithm, search GitHub/crates.io/npm live for 2–3 high-star, permissively licensed repositories and integrate one directly. Never claim "no open-source option exists" from memory.**

That same day, wiring **GitHub Actions + self-hosted `actions/runner` + `cargo-nextest` + `sccache` + `dorny/paths-filter`** brought three build machines online within one hour. From there, our orchestration layer evolved into a **four-layer composable open-source stack**.

---

## 2. Four-Layer Open-Source Stack

```mermaid
flowchart TB
    subgraph L1["1. Dependency Graph & Top-Level Session Execution"]
        L[(Domain Ledger<br/>4 States + Milestones)] -->|one-way DAG mirror| BD[Beads bd + Dolt<br/>dependency graph / ready view]
        L <--> SY[OpenAI Symphony pattern + Dispatch script<br/>issue → isolated worktree → top-level session]
    end

    subgraph L2["2. Cluster-Wide Live Resource Scheduling"]
        NM[HashiCorp Nomad<br/>live CPU MHz · Memory MB · preemption]
    end

    subgraph L3["3. Heterogeneous Fleet & NAT-Friendly CI/CD"]
        JIT[nomad_gha_jit_dispatcher.py<br/>ETag 304 zero-quota poll + official generate-jitconfig] -->|priority=95 preempt| RUN[Self-hosted Ephemeral actions/runner<br/>one job then destroy]
        XV[Linux Multi-Xvfb Virtual Desktop Pool<br/>concurrent non-OS-specific desktop UI/E2E]
        POOL[Tiered Compute Pool<br/>Cloud Spot Linux → Windows LAN → Mac Nodes → Primary Spillover]
    end

    subgraph L4["4. CI Acceleration Trio"]
        CI[dorny/paths-filter + sccache + cargo-nextest]
    end

    SY --> NM
    JIT --> NM
    NM --> RUN
    NM --> XV
    NM --> POOL
    RUN --> CI
    POOL --> CI
```

### 1. OpenAI Symphony Pattern + Domain Ledger
- Deterministic program dispatches; each worker runs as a **top-level coding session** in its own worktree/branch (`symphony-core/GH-*`), eliminating expensive AI parent conversations whose only job was waking sub-agents.

### 2. Beads (`bd` + Dolt) as a One-Way DAG Mirror
- Our file ledger remains the source of truth while a bridge mirrors items, priorities, repo labels, and blockers into **Beads (`bd` + Dolt)** for dependency-aware `ready` views.
- **Production gotcha**: when a parent ticket waits on its own child, writing both a parent edge and a blocker edge creates a cycle that `bd` rejects—and blocked parents hide their entire subtree. Fix: **store the original parent ID in `metadata`, keep only the blocker edge while blocked, and restore the parent link once unblocked.**

### 3. Static Slots → Elastic Colab → HTCondor → HashiCorp Nomad
1. **Homegrown static slots (`1/1`, `3/3`)**: blocked work even when machines sat idle.
2. **Decoupled coding vs. building + 6×51 GB Linux Colab builders (Nov 26 → Dec 9)**: turned the primary workstation into a zero-heavy-compile command center while offloading builds and memory-heavy headless regressions to Colab.
3. **HTCondor trial**: gave us custom ClassAds and `startd-cron` disk telemetry, but `condor_now` and default claim reuse routed jobs onto user-held nodes (requiring `CLAIM_WORKLIFE = 0`) with high operational overhead.
4. **HashiCorp Nomad + Cloud Spot Linux (late Dec)**: retired Colab completely and unified scheduling under Nomad across CPU MHz, Memory MB, node spread, and priority preemption. Hard boundaries remain strictly physical/human (user-held machine, critical memory pressure, low build disk, OS constraints).

Compute routing follows a clear cost/throughput hierarchy: **Cloud Spot Linux → Local Windows workstations → Dedicated Mac build node → Primary workstation (bounded non-release spillover only)**.

### 4. NAT-Friendly Ephemeral JIT GitHub Actions Runners
Running self-hosted GHA runners across home/office NAT + cloud Spot nodes usually hits two walls: no public IP for webhooks, and persistent runners leaking state and RAM.

Our zero-dependency dispatcher ([reference/nomad_gha_jit_dispatcher.py](../../reference/nomad_gha_jit_dispatcher.py)) solves both cleanly:
1. **ETag conditional polling (`0` quota on `304`)**: polls queued/in-progress runs with `If-None-Match`; unchanged responses cost zero GitHub API quota and need zero inbound webhooks.
2. **Idle runner reuse + Nomad deduplication**: only dispatches when no online idle runner matches and no Nomad ephemeral job is already in flight for that GHA job ID.
3. **Official single-use encrypted JIT config**: calls `POST /repos/{repo}/actions/runners/generate-jitconfig`.
4. **High-priority Nomad batch dispatch (`priority = 95`)**: preempts background dev builds, runs one CI/release job cleanly, and exits. If Nomad dispatch fails after minting a JIT config, it immediately deletes the orphan GitHub runner registration.

### 5. Function-Level Concurrency, Syntax-Aware Merging & Fine-Grained Build Caching (Without Shredding Large Files)
Human developers rebase once or twice a day, so Git's default line-based 3-way merge feels tolerable. When 30–50 coding agents concurrently edit the same multi-thousand-line files and rebase dozens of times a day, line-based merging explodes with false conflicts—even when two agents edit completely unrelated functions or append separate helpers. Many teams respond by artificially chopping coherent files into dozens of tiny fragments just to appease agents.

We took the opposite route—pushing locking, merging, and caching down to **function / fine-grained granularity** while keeping natural file structure intact:
1. **Function-level atomic symbol locks (`tree-sitter`)**: parse `.rs/.ts/.tsx/.js/.py` into a `dir -> file -> top-level function/class/method/React hook` tree in SQLite WAL. **If a parent matches, inspect children; only identical atomic symbols serialize.** Two agents touching different functions in the same large file run concurrently.
2. **Function-level Git merge (`mergiraf`)**: wire open-source [`mergiraf`](https://mergiraf.org/) as Git's syntax-aware merge driver (one-command setup in [reference/setup_mergiraf.sh](../../reference/setup_mergiraf.sh)), automatically resolving adjacent non-overlapping function edits on rebase.
3. **Fine-grained build caching + Linux Multi-Xvfb Pool**: pair `dorny/paths-filter` + `sccache` (cross-worktree/cross-host build cache) + `cargo-nextest` so editing one function avoids full rebuilds; run non-OS-specific desktop UI/E2E concurrently across isolated Linux `Xvfb` virtual displays (`:101..:106`).

---

## 3. Breaking Large-Feature Starvation at High Concurrency

By December 10, high concurrency exposed a painful failure mode: **our board recorded ~8,000 returns to `working` in a single day (~1,000 closed).** Under FIFO ("first ready, first merged"), small fixes landed continuously and shifted shared paths/contracts, repeatedly breaking large multi-day branches. Splitting a large feature across multiple workers reintroduced handoff overhead and context loss.

Four changes broke the cycle:

1. **Same-owner incremental landing (upfront commit milestones)**: keep one owner end-to-end, but define mergeable milestones when creating the ticket so the same worker lands vertical slices progressively—paired with an independent review check for **half-wired dead UI entrypoints**.
2. **Large-change-first merge ordering** ([reference/merge_ordering.py](../../reference/merge_ordering.py)): sort ready branches by `user_named -> priority (P0 -> P1 -> normal) -> effective product source lines DESC -> state_since ASC`. Lockfiles (`Cargo.lock`, `package-lock.json`), JSON, docs, images, and test files are excluded from line counts so lockfile churn never masquerades as a large feature.
3. **Evergreen trunk decoupled from pruned release branches**: merge fast onto trunk; cut `release/prune-*` branches when shipping so one flaky item can be pruned without stalling the entire release. User-designated must-ship features lock into the next release gate and cannot be deferred silently.
4. **Deterministic 3-hour release train & anti-starvation priority**: dropped redundant cumulative-diff code review at the release gate (which had stalled 15 consecutive green dual-platform builds behind 266+ stacked commits) and retired the AI "release approval" role (which had spawned 70 sub-tickets and burned through 17 version numbers without shipping). Replaced with a deterministic 3-hour release train (skip on zero product changes; P0/user-named ships immediately; if multiple versions are green, ship latest only; auto-launch cloud black-box RSI testers for 1.5 h then auto-stop billing), plus top build-queue priority for release blockers (after three 30-second blocker fixes once waited 3 hours at positions #70–#87 behind 123 cloud jobs).
5. **Two-tier concurrency caps + 86-ticket zombie purge + strict P0 criteria**: when 99 merged tickets in 24 hours triggered 914 frontier dispatches and 598 sub-tickets—with 160 low-priority `s1-*` tail tickets causing $O(N^2)$ rebase/compile thrashing—we purged **86** stale/orphan/old-version zombie tickets, capped low-priority S1 concurrency at **2** and normal non-P0 business work at **4** (100% exemption for P0, user-named, and release blockers), and codified four strict P0 criteria.

---

## 4. Review-Driven Targeted E2E & Anti-Overdefense

- **Review outputs the targeted E2E plan**: instead of blindly running full E2E on every release, the clean-context PR reviewer emits structured `targeted_e2e` module tags (unioned with path-to-module maps, explicitly checking cross-process/cross-repo directories, locks, and wire protocols).
- **Complex real fixtures, zero fake mocks**: product code forbids adding mock/stub unit tests; E2E must exercise complex real models with doors, hardware, drawers, and nested assemblies, covering every user operation end-to-end.
- **Braking the AI reviewer's "infinite edge-case" trap (archive long-tail findings instead of starving P0s)**: single-PR clean-context reviews caught **46.8%** real defects and stayed mandatory—but we discovered a counterintuitive failure mode: **an AI reviewer can always invent another extreme edge case.** One P0 performance fix (diagnosed in 2 min, fixed in 85 min) got trapped in 14 whack-a-mole review rounds spawning 57 sub-tickets and nearly 20 hours of delay; meanwhile 160 low-priority `s1-*` tail tickets competed with real P0s for build machines and hotspot files. Fix: keep hard S0 vetoes strictly to true boundaries (crash/deadlock, customer data corruption, privilege escalation, wrong production/quoting output, credential leaks), apply **round-decay penalties** on round 3/4+ extreme-edge nitpicks, and **archive long-tail findings without dispatching them against P0 compute** (or cap them tightly). Complemented by a 6-hour 7:2:1 cross-module heterogeneous dual-blind audit (70% recent change blast radius / 20% oldest core module watermarks / 10% standard-model code spotlight; silently exits with zero cost when trunk has zero new commits).
- **10× native performance bar & isolated login keychain**: benchmarked the new native desktop app against the legacy plugin baseline (~10× faster is normal; parity or slower counts as a confirmed performance bug checked in every RSI wave), and enforced isolated keychains for local login E2E on the primary workstation before production signing certificates land.

---

## 5. Long-Term Anti-Entropy Guardrails

1. **Slim Constitution (≤8 KB `AGENTS.md`) + Progressive Skills**: keep always-loaded rules tiny to prevent truncation and attention dilution; load domain procedures on demand via skills and archive rationales in `AGENTS-HISTORY.md`.
2. **Shared-Core Ratchet + Single Frontend Source of Truth**: when maintaining two clients (legacy host plugin + standalone desktop app), split tickets into three layers (`shared` / `app` / `plugin`) and froze legacy non-presentation files in a shrink-only ratchet (514 files / 11,534 functions on the legacy client and 123 files / 2,340 functions on the standalone client), forbidding AI from translating legacy logic by hand or monkey-patching shared frontend bundles so both clients ship directly from one shared Rust core and one frontend build.
3. **Upstream Model Verification Gate (catching silent cache misses)**: after investigating unexpectedly high costs and poor vision on a proxy endpoint, we found the SDK only sent `prompt_cache_key` for the official host—dropping cache hit rate to **6%–29%**—and omitted `detail: "high"` on images; fixing both restored cache hits to **99.1%** within two turns. Every new model endpoint or proxy must now pass live Prompt Cache hit-rate and high-resolution vision checks before taking traffic.
4. **Cloud Cost Postmortems**:
   - Never snapshot a working Spot builder into a custom image without cleaning temporary workspaces first (one unclean snapshot baked 56 GB of old Symphony workspaces + 47 GB of caches + 25 GB of swap into a 200 GB base image, doubling disk cost per Spot instance).
   - Route same-VPC cloud test nodes to internal API servers over private VPC IPs instead of hairpinning through public internet bandwidth.

---

## 6. What We Are Learning Next from `poteto/noodle`

Composing Nomad, Beads, Symphony, and GHA JIT solved our heavy production bottlenecks—yet our own orchestration scripts still grew to 285 files and dozens of scattered `*-LATEST.json` state snapshots.

Comparing against [poteto/noodle](https://github.com/poteto/noodle) (see [Multi-Agent Comparison](../superagent-comparison.md)), our next control-plane simplification targets three ideas directly from Noodle:
1. **Single-writer event reduction (`Ingest → Reducer → Projection`)** so `BOARD.md` and `*-LATEST.json` become deterministic projections of one canonical state rather than independently mutated files needing reconciliation scripts.
2. **`Mise` single-snapshot brief + two-phase proposal validation** so the coordinator reads one compact snapshot and emits declarative action proposals validated by deterministic code before execution.
3. **Periodic `/meditate`-style pruning** to retire dead dispatch scripts and conflicting rules before the orchestration harness becomes a legacy monolith of its own.

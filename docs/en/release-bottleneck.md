# When Dozens of AI Agents Write Code, the Bottleneck Moves to Shipping: A Multi-Agent Release Postmortem

Our agents could fix 50 to 100+ issues a day. A single release took 5 hours and carried 4 or 5 of them.

That was the real state of our AI development factory last month. I'm building APlus, a SketchUp cabinet-design plugin for furniture factories: a Rust core, a Ruby shell, a web front end, plus a cloud backend. Dozens of fully automated AI workers (mostly GPT-6.2 Sol, with Gemini Neon on UI and deep performance work) change the same production repository at once. Every release is built from the same source on macOS and Windows, launched and operated inside real SketchUp, saved and read back, then encrypted, packaged, published and verified.

Writing code is no longer slow. Merging what dozens of agents wrote, and shipping it, is.

In my last post I said this system has an obvious barrel effect: fix the shortest stave and the next one shows. Once development throughput went up, the shortest stave became the release. This is the full postmortem of fixing it.

Six points:

1. Once concurrency reaches dozens, the bottleneck moves from writing code to integration and release.
2. Old ideas (trunk-based development, merge queues, optimistic concurrency) still work. The key step is sending each conflict back to its author.
3. The sneakiest problem in AI-built infrastructure is the half-finished migration: the new architecture is in place, and the old logic is still quietly running.
4. The classic flaw in AI-written scheduling scripts is one big lock held from the moment a command starts until it exits.
5. A model's bottleneck is its context: it gets stuck in a local view. A sentinel exists to break that, and self-healing is what the sentinel produces.
6. The rules you write for AI can over-defend too.

At the end there's an open-source reference implementation (the 2-minute driver, the sentinel, self-heal and the desktop pet) that you can run as-is.

## 1. The more concurrency, the slower a centralized release

### Symptom

Across the last 5 releases before the change, each took 4.2 to 8.4 hours, about 5.2 on average, and after kicking out bad changes each shipped only 4 or 5 items. That's about 24 shipped items a day, one an hour, far behind development.

### Root cause

The old flow: each worker branched from the last release, finished, and dropped the branch into "awaiting release." There was one gate and one release worker, which had to stitch every diverged branch together on the spot.

With N branches, pairwise conflicts grow as N². The more concurrency, the worse the stitching. Three to four of every five hours went to the same loop: stitch → preflight fails → bisect for the bad change → kick it out → restitch → rebuild.

### Fix: evergreen trunk + parallel merge queue + conflicts routed back

```
Before:
  worker A ─┐
  worker B ─┤
  worker C ─┼──▶ stitch at the gate ──▶ preflight fails ──▶ bisect ──▶ restitch ──▶ ship 4–5
  … N ──────┘        (every conflict resolved at one point, O(N²))

After:
  worker A ──┐                          ┌──▶ clean: lands in trunk
  worker B ──┼──▶ merge queue (parallel)┤
  worker C ──┘                          └──▶ conflict: sent back to the original worker
                                                 │
  trunk (evergreen, always shippable) ◀──────────┘
       │
       └──▶ release: cut from trunk, freeze, encrypt, smoke test, publish
```

1. **An evergreen `trunk`, separate from the release branch.** It is always in a shippable state.
2. **A merge queue running in the background, in parallel.** Candidates are grouped by non-overlapping files and merged pairwise in a tree-reduce, each group running a ~3-minute source-only fast gate. Clean ones land in `trunk` continuously. Branches carrying old dirty history are verified in isolation, so a shared bad ancestor can't lock up bisection.
3. **Conflicts are resolved by their authors, not at the release gate.** If a branch conflicts with the latest `trunk`, the merge queue sends it back to the worker that wrote it, which rebases, tests and resubmits in its own context. N² conflicts at one gate become N workers each resolving their own, in parallel.

Step 3 is the heart of it. The best resolver of a conflict is the worker that wrote the code: its context holds the full intent of the change. Asking the release worker to resolve other people's conflicts means guessing the intent of dozens of changes it never saw.

### Data

On the day we switched, 45 old conflicting branches were sent back to their original workers at once. Within 20 minutes 42 were done, 39 of them verified directly. Freeze to publish measured 24 minutes.

## 2. The half-built evergreen trunk: cutting from trunk, then stacking unvetted branches on top

This was the sneakiest trap in the whole change, and the one most worth a postmortem.

### Symptom

After the evergreen trunk went live, releases were still slow.

### Root cause

Two things stacked:

- **The release script was only half changed.** Its starting point was now "cut from `trunk`," but the old stitching logic below it was still there: it also stacked every branch that hadn't yet entered `trunk` or passed the merge queue gate on top of `trunk`. The benefit of the evergreen trunk was cancelled out, and the gate went back to stitching on the spot.
- **Trunk quietly fell back to the old path.** When the previous release shipped, the same record in the settlement ledger (a JSON file) read `integrated` on the release branch and `pending` on `trunk`. The field conflict stopped `trunk` from syncing. The release script saw `trunk` was behind and silently fell back to the old stitching path, without reporting any error.

### How it was found

Not by an AI. The GPT worker running the release was buried in specific errors, fixing local problems one at a time, each fix reasonable.

I asked one question from outside: if we already have an evergreen trunk, shouldn't a release be a single cut? Why are we still stitching after the cut?

Following that question down showed the whole architecture had been migrated only halfway.

### Fix

- Releases are **cut only from `trunk`**. The script is forbidden to stack any branch on top.
- Already-released ledger records are merged back into `trunk` automatically, with the released state winning, so a field conflict no longer blocks the sync.
- Items already in `trunk` are skipped instead of reprocessed.
- Merge conflicts are still routed back to the original worker.

After this, release time is decoupled from development concurrency: however many workers are running, a release is one cut from `trunk`.

### The lesson

AI is good at fixing an error. It is not good at noticing that the error should not exist. A half-done migration with old and new logic side by side looks right at every step. You only see it by standing at the destination and asking, "What was this supposed to look like?"

That question comes back in section 4. Only this time, I'm not the one asking.

## 3. One lock, held from the door to the exit

### Symptom

The background dispatch round, scheduled every two minutes, was badly congested. Measured over 24 hours: median round 4.7 minutes, p90 42 minutes, longest 100 minutes.

Live process captures showed one round holding the lock for 10 minutes 38 seconds while 8 to 36 workers that only wanted to write progress waited outside for over 15 minutes.

### Root cause

Process captures plus a waterfall chart showed two problems stacked:

1. **The lock was far too coarse.** The whole shared ledger had one global exclusive `flock`. Early scripts took the easy route: every command grabbed the lock on entry and released it on exit. So a pile of slow work unrelated to writing the ledger ran inside the lock:
   - `lsof` and `du` over 500 directories;
   - `git log` and `git apply --check` over 100+ old release receipts;
   - SSH to the cloud to pull feedback;
   - re-rendering a 322 KB Markdown dashboard at the end of every command, 1.8 seconds on its own.

   Worst of all, the external machine-picking script held this lock for the full 6 minutes of a build.
2. **Two scheduled jobs relayed the lock.** An old 5-minute job and the new 2-minute job ran the same full checks. As soon as one released the lock, the other took it.

### Fix

- Retire the duplicate 5-minute job. The one thing only it did (syncing in-app user feedback) moves into the 2-minute job on a 5-minute beat.
- The ledger is **unlocked by default**: reads and computation happen outside the lock; only the few milliseconds of actually writing hold it, and the lock file is opened only when needed.
- Writes use **optimistic concurrency**: re-read the latest state on disk right before writing. If someone already closed the ticket, skip; if someone just wrote a receipt, merge; the Markdown dashboard is rendered outside the lock and swapped in atomically with `os.replace`.

### Data

| Metric | Before | After |
| --- | --- | --- |
| Dispatch round | 15–100 min (p90 42 min) | 60–102 s, zero failures |
| Read-only query latency | queued behind the lock | 0.09 s |
| Handles waiting on the lock | up to 36 | 0 |
| Key guard tests | 30 min | 3 min (11.4×) |

This kind of lock isn't unique to AI; humans write it too. But when AI writes infrastructure it leans toward "lock first," because in that moment it's the least likely to go wrong. The problem is that it only stays right while concurrency is low.

## 4. The sentinel: a model's bottleneck is its context

The first three traps have something in common. None is about the ability to write code. All are about field of view. GPT didn't see the half-done migration while fixing the release script; it didn't see dozens of workers queuing outside while writing the lock.

This section is how I think about that, and how we turned it into part of the system with a sentinel and self-healing.

### Models get stuck in a local view

A worker doing a concrete job fills its context with precise information: this file, this error line, this test output. The deeper it goes, the more precise the information and the narrower the view.

Often a concrete job still needs a human not because the human writes better code, but because the human's head isn't stuffed with those details. Standing higher up, the human has a wider view and can see that the agent has drifted. "If we have an evergreen trunk, why are we still stitching?" in section 2 is exactly that kind of view.

### Subagents are one answer to this, but they lose information

The mainstream approach is subagents: the main session sends a subagent to read files or logs and bring back only a conclusion, keeping its own context from filling up.

That is itself an admission of the property above: context is scarce, and a full context sees poorly.

But in our experience, splitting too far loses information. The subagent doesn't know why the main session wants those things read, and the main session gets back a compressed conclusion. Each side is missing half, and the crucial connection often falls in between.

### The sentinel does the opposite: it doesn't split the work, it watches the direction

The sentinel takes the opposite approach. It carries none of any worker's tasks and knows nothing about any ticket. It carries one standard only: **what a healthy system looks like.** Then it uses a clean context to find exactly where things are stuck.

It works like a north star. It doesn't walk the path; it tells you, through the fog, whether you've drifted.

We now run two layers of sentinel:

- **A script sentinel finds "it's stuck."** Deterministic checks, zero tokens. It runs inside the same 2-minute loop, the full check takes 0.28 seconds, and it prints nothing when things are healthy. It watches only the three places most likely to stall silently:
  - a release frozen for more than 60 minutes and not yet published;
  - the merge queue throwing an uncaught exception, or holding the lock silently for more than 45 minutes;
  - the dispatch script failing 3 or more times in a row.
- **A clean-context AI sentinel finds "why it drifted."** Two things from my last post are really this. Before a GPT change moves to awaiting release, a fresh GPT session that didn't write the code reviews it for over-blocking. Performance problems go to Gemini Neon, which reads the whole chain end to end and saw at once that "building the geometry takes 78 milliseconds; the other 33 seconds are wrapper." Neither is smarter. Each just has a cleaner context.

### Self-healing is what the sentinel produces

Once the sentinel finds a **concrete** stuck point, things become clear: is it a script problem, a machine problem, or a process problem? A concrete stuck point can become a concrete ticket.

So self-healing isn't another system. It's a byproduct of the sentinel:

```
Script sentinel (0.28 s, silent when healthy)
   │ hit: release frozen too long / merge queue error / dispatch failing repeatedly
   ▼
De-duplicate by failure signature (6-hour cooldown per signature, at most 2 open)
   │
   ▼
Open a self-heal ticket on the same ledger, with evidence attached
   │
   ▼
The existing dispatch starts a clean-context GPT-6.2 Sol worker
   │
   ▼
Find root cause → fix the script → add tests → commit → watch next round recover → close
```

We kept one deliberate restraint: **no second dashboard, no second dispatcher.** A self-heal ticket is an ordinary ticket on the ordinary path.

It fired on the first day: the sentinel opened the ticket at 09:11, a worker picked it up at 09:14 and closed it at 09:19, having located the problem, fixed it and passed 17 tests. No human involved.

### This is the system improving itself, recursively

Put these together:

1. Workers do the work and get stuck in a local view.
2. The sentinel stands outside the system and finds a concrete stuck point.
3. The stuck point becomes a ticket; a clean-context worker changes the system itself.
4. The changed system runs faster, the next shortest stave shows, and the sentinel goes looking again.

It's a very plain kind of recursive self-improvement (RSI): the model isn't getting stronger, the system is, through its own loop. I said earlier that bottlenecks move: speed up development and releases jam; speed up releases and CI jams; speed up CI and machine memory jams. The sentinel takes part of "find the next shortest stave" off my plate.

## 5. The rules you give AI can over-defend too

In a multi-agent system, AI keeps adding things to itself: new gates, new checks, new dashboards, new rules. Our rules file (AGENTS.md) once grew to 44 KB, past the truncation point some models use when reading context. The result: some models couldn't read all the rules and broke them more often.

We had several models review it independently and cut it to under 20 KB, keeping two main lines:

- **Guard only 5 hard red lines**: irreversible, money-spending or dangerous actions must wait for human approval. Every other ordinary decision follows the recommendation automatically, without bothering anyone.
- **Draw the waterfall chart first, then cut the big chunks of wasted work.** Don't add defenses nobody asked for.

The longer the rules, the worse the execution. That holds for people and for AI. And notice that this is a context problem again: the more rules you write, the less context is left for the work.

## Closing: where the human adds value

Looking back, every one of these traps was right in isolation:

- each worker branching from the release: fine;
- the release script cutting `trunk` and then stacking branches: looks safer;
- grabbing the lock on entry: least likely to corrupt the ledger;
- adding one more prohibition to the rules: looks safer.

AI is already good enough at single points, but it gets trapped in the ticket and the error in front of it. With dozens of agents working at once, the system-level bottleneck isn't inside any ticket. It's between tickets.

So in the multi-agent era, the most valuable place for a human isn't watching agents write code. It's standing outside the system and asking from first principles: what was this supposed to look like, and why isn't it?

The next step is to hand part of that question over too: to the sentinel, to a clean context. The human defines what "healthy" looks like; the system finds the gaps and fixes them itself.

## Take it and use it

This time I've put a reference implementation in the open-source repo: the smallest runnable skeleton of this system, with the project details removed.

- `ledger.py`: one JSON file per ticket, four states; reads never lock, writes lock for milliseconds and re-read first.
- `tick.py`: the 2-minute driver, no AI. Ordinary decisions follow the recommendation after 3 minutes; it dispatches, wakes the original owner, flags stuck tickets, and wakes the coordinator after 30 minutes.
- `sentinel.py`: sentinel and self-heal. Signature de-duplication, cooldown and a cap; what it opens is an ordinary ticket on the same ledger.
- `runners.example.json`: how to start workers with Codex, Gemini CLI and Claude Code.
- `pet/`: a macOS desktop pet, a floating pill you click to see lanes, running workers and decisions waiting on you; sample data included.

It runs in five minutes. Then adapt it to your own project.

GitHub: https://github.com/LaiHu2002/reliable-agent-dispatch

## Not yet verified

- **Overall release throughput.** A release has a fixed cost of about 1 to 1.5 hours and can carry 15 to 30+ items, which estimates a steady state of 150 to 250 items a day, 6 to 10 times the old rate. That's a design estimate and needs several days of continuous running to confirm.
- **Long-term effect of routing conflicts back.** The first run cleared a backlog of 45 at once. Conflict rate and resolution time for everyday small batches haven't been measured yet.
- **Sentinel coverage.** It watches only three kinds of stall today. Which silent stalls it still misses, the next incident will tell us.

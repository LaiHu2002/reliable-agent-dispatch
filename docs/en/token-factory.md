# ~700 Billion Tokens Later: How I Built a Code Factory as a One-Person AI-Heavy Shop

Over the last eleven months, I burned close to 700 billion tokens.

I'm building, mostly alone, a SketchUp cabinet-design plugin for furniture factories: a Rust core, a Ruby shell, plus a cloud backend, a web UI and production export. The codebase took over 15,000 commits this year, and since September we've shipped from version 1.0.142 to 1.0.313. At 7 a.m. today my dashboard read: 30 lanes, 50 tickets in progress, 30 waiting for release, 139 finished today. AI does all of that work. I set direction and answer the questions the agents can't settle on their own.

Five points in this post:

1. My setup: which models and what it costs.
2. The whole system is one loop, and what drives it is a script that runs every two minutes, not an AI.
3. A factory needs an observer's window. I built myself a desktop pet.
4. Humans can't be online 24/7, so feedback has to be triaged: only a few things must wait for me.
5. Split the roles between models: GPT builds, a clean-context GPT reviews for over-defense, Gemini looks at the whole picture.

## ⚠️ This might not be for you

If you open one or two chats a day to write code, this setup is overhead. It's for people with more work than one person can watch, who are willing to pay subscriptions to keep the machine running on its own, and willing to spend time maintaining the machine itself.

## 1. The setup: ledger and subscriptions

**Subscriptions:**

- 4 × ChatGPT Pro ($500/month each), all used for Codex.
- 1 × Google AI Ultra ($200/month), for Gemini, with Colab compute credits included.
- 1 × Claude Pro, for talking things through with Claude, writing, and checking on the system.

**Token ledger:**

| Source | Tokens |
| --- | --- |
| Codex on my current Mac | ~548B |
| Claude on my current Mac | ~59B |
| Codex on my old laptop (Jan–Jul) | ~74B |
| Total | ~681B |

In November I averaged about 9.4B tokens a day.

![](../images/token-factory/en-1.jpg)

## 2. The whole system is one loop

![](../images/token-factory/en-2.jpg)

Think of it as a loop:

**Input → board → driver → coordinator → worker → awaiting release → release → back to the board.**

### Input: every problem becomes one row on the board

Work comes from three places:

- **WeChat feedback groups.** A script counts new messages first and only wakes a dedicated evidence session when there's something new. That session turns screenshots, recordings and messages into tickets.
- **The in-app feedback button.** Users attach a screenshot, minimal repro steps, and a local environment bundle the plugin exports. The format is fixed, so an agent can reproduce right away without back-and-forth.
- **Directions I work out with my advisor sessions.** For example, "squeeze another round of performance out of these four hot paths." These become tickets too.

Wherever it comes from, it becomes one row on the board, in one of four states: in progress, waiting on me, awaiting release, done.

### The driver: a script that runs every two minutes

The thing pushing the loop isn't an AI. It's a system scheduled job that runs every two minutes. What it does is boring:

- Reconcile: is anyone actually working on each in-progress ticket?
- Dispatch: open a fresh top-level session for each new ticket and hand it to the right worker.
- Resume: if the original worker stopped, wake it up to continue, rather than bringing in someone new.
- Archive: put finished sessions away.
- Flag: if a ticket hasn't moved 15 minutes after dispatch, or the same red flag sits unhandled for 30 minutes, wake the coordinator.
- Default to the recommendation: if an ordinary decision gets no answer in 3 minutes, execute the recommended option and log it.

The key decision here: **no AI in scheduling.** I used to have an AI as the manager. It forgot things, stalled, invented its own process, and ate a lot of tokens. With a script, when to dispatch, to whom, and who's timed out are all deterministic.

### The coordinator: shows up only when the script calls

The coordinator is a standing session (GPT-6.2 Sol, high effort). It doesn't write code or run acceptance tests. It only handles the blockers the script names: a worker still stuck after being woken, two lanes in conflict, machines running out. It looks for another way through, then wakes the original worker with the new approach, or switches machines or entry points.

### Workers: one problem, one session, all the way through

Each ticket has a runner that decides who gets it:

- **GPT (Codex):** opened as a top-level session through Codex's app-server. One session goes all the way: locate, fix, test, build, operate the real thing inside SketchUp, and register the candidate for release.
- **Gemini Neon:** launched through the Antigravity CLI, mainly for UI, interaction, release notes and deep performance work.

Each worker gets its own worktree, branch and build directory, so they don't step on each other.

## 3. A factory needs an observer's window

![](../images/token-factory/en-3.jpg)

Once the system was running, I hit a problem I didn't expect: **I'd become detached from the project.** With dozens of sessions running at once, I couldn't tell who was doing what, which machine was nearly full, or how many tokens I'd spent today.

So I built myself a desktop pet. Normally it's a small floating bar in a corner of the screen. Expanded, it has four tabs:

- **Tasks:** how many lanes, how many running, how many awaiting release, how many done today, and how many items truly need my decision.
- **Feedback:** which user reports are being worked on and whether they're fixed.
- **Machines:** memory and load on local machines and cloud build nodes, and where it's tight.
- **Tokens:** usage today and this month.

It makes no decisions for me. It just lets me glance at whether the factory is running normally. A machine that's supposed to run on its own for a long time has to give a human an observation window, or you're left guessing.

## 4. Triage feedback: human bandwidth is the most expensive resource

A piece of feedback might be a bug, a feature request, or a user misunderstanding. In theory a human should judge each one. But I can't sit at the computer 24/7, and even when I'm there, my head can't handle dozens of them.

So I split them into two groups:

- **Things that must wait for my real approval:** cloud deploys, writing customer or public data, permanent deletion, credentials, permissions, shutting down or logging out machines. The script never executes these on a recommendation. If I don't answer, it reminds me every two hours.
- **Everything else goes ahead:** the coordinator hands it to a worker to infer intent and judge whether it's worth doing. If the recommendation is to do it, the worker starts, and I get a note with the recommended approach and what happens if I pick otherwise. If I don't reply in 3 minutes, it follows the recommendation.

I can step away for an afternoon and the factory keeps going. If it builds something I don't want, the cost is small: **just don't merge it into the release.** The code sits on its own branch and affects no one else.

Waiting for me to answer is more expensive than the AI getting something wrong.

## 5. Split roles: building, reviewing and the big picture go to different models

### GPT builds reliably, but over-defends

GPT-6.2 Sol is the workhorse. Following a clear ticket, writing regression tests, respecting gates, verifying on both platforms: it's very solid.

But it has a habit I can't train out of it: **it adds defenses on the side.** Ask it to fix one problem and it adds a few checks along the way: hard-coded sizes, hash comparisons, identity checks, reject the whole operation if any one piece fails. I've had many incidents where these extra checks blocked normal features, and users hit errors on their first try.

I tried writing "don't add defenses nobody asked for" into the skills and rules, over and over. It didn't work. I tried having it review its own work. It couldn't catch it either: the context that wrote the code is the same one reviewing it, so it can't see its own blind spot.

### The fix: a clean context whose only job is catching over-blocking

What finally worked in practice: **before a ticket moves from "in progress" to "awaiting release," the script opens a new worker with a clean context to do an independent review.** The reviewer isn't the author and shares no conversation history.

It answers one question only: will this change make a normal user operation fail, get rejected, or get voided as a whole? It checks against a list of normal variations:

- Another computer: different path styles on Mac and Windows, a user folder with Chinese characters or spaces.
- Another screen: 125% or 150% scaling, a window that isn't maximized.
- Data saved by the last five versions, large libraries, deep nesting, very long names.
- Rerunning in a new folder, doing it again after a restart, doing the same step twice.
- No network, slow network, the cloud occasionally timing out.
- Legal but unusual input: 0, empty, very large, decimals.

It's not allowed to suggest adding any checks, validation, fallbacks or retries. Only a few things should truly be blocked: corrupting customer data, overstepping permissions, wrong quotes, wrong production output, leaking credentials. Findings go back to the original ticket and wake the original worker to fix them. Until they're handled, the change doesn't go into the release.

For modules with especially high production stakes, I add an independent Gemini review on top and cross-check the two.

### Gemini Neon: the big picture

Gemini Neon deserves a special mention here.

We have a corner-cut feature where clicking "Apply" took over 30 seconds. GPT and Claude worked on it for months. Each pass fixed one segment, but the total wait never came down. I gave the problem to Neon and asked it to read the whole chain end to end. Its conclusion: **actually building the geometry in SketchUp took 78 milliseconds. The other 33 seconds were wrapper.**

![](../images/token-factory/neon.png)

It surfaced 31 problems in one pass, and each one looked perfectly reasonable on its own:

- One ticket made every hole its own definition to fix single-hole editing. Another ticket attached two observers to every definition. Each change was fine alone. Together they produced 2,000 to 4,000 observers.
- One ticket stored the full expanded raw data in the history record so nothing would be lost. Another added normalization and compression to large requests. The result was a 9.37 MB history record serialized, transferred and hashed several times on every operation.

Why did GPT miss this for months? Not because it's dumb. It was structural: every ticket said "fix this one symptom," and the rules demanded minimal changes with no scope creep. So nobody stepped outside the ticket to lay the whole chain (front end → Ruby → local service → Rust → SketchUp) on one table and read it start to finish. Neon, reading through with a long context, is good at working backward from a first-principles question like "why did 78 milliseconds become 33 seconds?"

My split now: **GPT builds, a clean context reviews for over-blocking, Neon looks at the big picture and does deep performance work.**

## 6. Builds go to the cloud; local machines do real-device testing

Rust builds eat memory. My four local machines (two Macs, two Windows PCs) used to max out their memory when several lanes compiled at once, and real-device testing had to wait in line.

The Google AI Ultra subscription includes Colab compute credits. I keep three high-memory Colab nodes running all the time, each with 51 GB of RAM and 8 cores, and the three together cost only about 0.78 compute units an hour. All Rust builds now run there, and the local machines focus on real operation inside SketchUp, signing and encrypted packaging.

![](../images/token-factory/colab.jpg)

This did more for throughput than switching to a stronger model: real-device tests no longer wait on builds, and builds no longer crowd out real devices.

## 7. The method is just a shape; the real work is finding bottlenecks

This setup grew to fit the shape of my project. Copying it as-is may not fit yours.

What's worth taking away isn't any particular script but a habit: **keep discussing the system's own bottlenecks with the AI.** Where is our process stuck right now? Slow dispatch, builds queuing, acceptance tests waiting for machines, or everyone waiting on me?

This system has an obvious barrel effect. However strong the models are, if one step jams, the whole line stops; fix the shortest stave and output jumps right away. Every design above (script scheduling, feedback triage, independent review, cloud builds) was added this way, one stave at a time.

Next time I want to write about exactly that: how to keep finding the system's weakest link, and a method for iterating on the machine itself.

## Golden rules

1. Schedule with scripts, not AI. Give deterministic work to deterministic programs.
2. One problem, one session, all the way through. If it stops, wake the same worker; don't swap it out.
3. Leave yourself an observation window. Whether the factory is running should be visible at a glance.
4. Apart from a few hard boundaries, go ahead on the recommendation. Not merging a wrong change is cheaper than stopping to wait for a human.
5. The context that writes the code must not be the context that reviews it.
6. Have a big-picture model read the whole chain, looking specifically for things that are reasonable alone and slow together.
7. Send resource-hungry work like compiling to the cloud. Keep local machines for what only local machines can do.
8. Keep asking: where is it stuck right now? Fix the shortest stave.

The dispatch method is open source on GitHub: https://github.com/LaiHu2002/reliable-agent-dispatch

If you're also running a real project on a pile of AI agents, I'd love to hear what your factory looks like.

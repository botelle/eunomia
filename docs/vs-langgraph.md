# eunomia and LangGraph, capability by capability

*A point-in-time comparison, read on 2026-12-03. eunomia is read from `main` at `7ccb247`.
LangGraph is read from its official docs at docs.langchain.com, against `langgraph` 1.2.25
(PyPI, published 2026-12-01). The docs pages carry no version or date of their own, and the
hosted product changes name often (LangGraph Cloud, then LangGraph Platform, then LangSmith
Deployment, now LangSmith Agent Server), so check a row against the current docs before
quoting it. Numbers are measured, each with its source ([Scale, measured](#scale-measured)).
The short version is in the [FAQ](faq.md#how-is-this-different-from-langgraph-or-other-agent-frameworks).*

## The line between them

**LangGraph coordinates the runs and state of graphs it executes. eunomia coordinates
external resources (branches, paths, merges, credentials, model quotas) that agents it does
not execute act on.**

An earlier version of the FAQ said agent frameworks "orchestrate model calls inside one
program". For LangGraph that is wrong. Its Agent Server is a distributed queue: API servers
and workers over Postgres and Redis, a lease on each run, at most one run per thread at a
time. Its LLM Gateway (beta) can sit in front of Claude Code, Codex and Gemini CLI and meter
their model calls. What holds is narrower: every exclusion mechanism LangGraph documents
(one run per thread, run leases, double-texting strategies) is scoped to its own threads and
runs. For side effects outside the graph, its guidance is to make them idempotent and to
re-check external state on resume, not to lock.

## What LangGraph provides

| Area | What it provides | Docs |
|---|---|---|
| **Graph and state** | `StateGraph` over a typed state schema; nodes return partial updates merged by per-key reducers; normal and conditional edges; parallel branches per super-step; `Send` for map-reduce; `Command` to update state and route in one step; subgraphs; a Functional API (`@entrypoint`, `@task`). | /oss/python/langgraph/graph-api, /use-subgraphs, /functional-api |
| **Persistence** | Checkpointers save state at each super-step per `thread_id` (in-memory, SQLite, Postgres, MongoDB, Cosmos DB, or custom). State history, `update_state`, replay and fork. A cross-thread `Store` for long-term memory. Three durability modes (`exit`, `async`, `sync`) trade speed against what a crash can lose. | /oss/python/langgraph/checkpointers, /persistence, /stores, /use-time-travel |
| **Fault tolerance** | `RetryPolicy` per node (defaults: 3 attempts, exponential backoff with jitter), node timeouts, error handlers for compensation. A retry or resume re-runs the whole node, so execution is at-least-once and external side effects must be idempotent. | /oss/python/langgraph/fault-tolerance |
| **Human-in-the-loop** | `interrupt()` pauses anywhere in a node; `Command(resume=…)` continues it. Patterns for approve/reject, edit state, and approval in an external system. Static breakpoints. Middleware for approving, editing or rejecting tool calls. | /oss/python/langgraph/interrupts; /oss/python/langchain/middleware/built-in |
| **Multi-agent** | Five documented patterns: subagents (supervisor-as-tools), handoffs, skills, router, custom workflow. The `langgraph-supervisor` README now recommends building the supervisor directly with tools. | /oss/python/langchain/multi-agent/index |
| **Deployment (Agent Server)** | API servers plus queue workers over Postgres and Redis. At most one run per thread at a time; a worker holds a lease on each run. Concurrent input on a busy thread is handled by enqueue, reject, interrupt or rollback. Cron jobs, completion webhooks, custom auth and per-resource authorization, MCP and A2A endpoints. Cloud, hybrid or self-hosted. | /langsmith/agent-server, /double-texting, /cron-jobs, /use-webhooks, /auth |
| **LangSmith** | Tracing and monitoring; offline evaluation with datasets and experiments; online evaluators; annotation queues for human review. Engine turns production traces into recommended fixes and can open a pull request. | /langsmith/observability, /evaluation-concepts, /annotation-queues, /engine |
| **Model and tool policy** | Model retry, fallback and router middleware. The LLM Gateway (beta) applies fallback chains and rate, spend and model-access policies. The Tool Gateway (beta) can block a tool call or require approval. | /langsmith/llm-gateway, /llm-gateway-coding-agents, /tool-gateway-policies |
| **Sandboxes and secrets** | Isolated code and filesystem environments; an auth proxy injects workspace secrets into outbound requests so the sandbox never holds the credential. | /langsmith/sandboxes, /sandbox-auth-proxy |

**Not found in the docs** (the doc set runs to well over a thousand pages, so this is "not
found", not "proven absent"): locks or leases on resources outside LangGraph's own threads
and runs; git worktree isolation; a forge, review or merge workflow; separation of author,
reviewer and merger identities; a policy for which model may run which step, scoped by
repository or path; orchestration of external coding CLIs as workers (the gateway meters
their model calls but does not arbitrate their actions against each other).

## Capability by capability

| # | eunomia capability | LangGraph | Verdict |
|---|---|---|---|
| E1 | Leases on shared resources (branches, paths, simulators, services; budget leases are advisory), with heartbeat and explicit takeover ([SPEC.md](../SPEC.md), [takeover.md](takeover.md)) | Agent Server leases its own runs and allows one run per thread | **Out of scope**: no lease on anything outside the graph runtime |
| E2 | One serial writer per contended resource: `main`, the vault, deploys | One active run per thread | **Partial analogue**: same principle, applied to a thread's state |
| E3 | One git worktree per lease; every agent reads content by commit SHA ([ADR-0001](adr/0001-orchestrator-workspace.md), [ADR-0005](adr/0005-pinned-repo-reads.md)) | Sandboxes isolate a filesystem | **Out of scope**: no git, worktree or SHA-pinning concept |
| E4 | A merged plan starts exactly one run; no work starts otherwise ([plan-dispatch.md](plan-dispatch.md)) | Cron jobs, webhooks, API-triggered runs | **Partial**: a trigger exists; "the forge merge is the authorization" would be your code |
| E5 | Scheduling on dependencies, path overlap, usage limits and policy ([plan-dependencies.md](plan-dependencies.md), [quota-gate.md](quota-gate.md)) | Task queue with priority and enqueue strategies | **Partial**: queues runs; knows nothing of file claims, dependencies on `main`, or subscription limits |
| E6 | Feature plans as the reviewed unit of work ([feature-plans.md](feature-plans.md)) | none | **Out of scope**: a process convention, not a runtime feature |
| E7 | Review routed by kind of PR, one rubric per kind ([ADR-0014](adr/0014-a-pull-request-changes-one-kind-of-thing.md), [ADR-0025](adr/0025-a-style-only-change-may-take-a-style-review-inside-declared-paths-with-screenshots.md)) | A router or conditional edge could route by kind | **Partial (buildable)**: the primitive exists; the kinds and rubrics do not |
| E8 | Black-box test lanes: a tester with no access writes tests from a contract ([test-lane.md](test-lane.md)) | none | **Out of scope**: would be one node; the isolation and contract are eunomia's |
| E9 | Two independent agent reviews and green CI, then a merge program re-checks forge state ([autonomous-merge.md](autonomous-merge.md), [fleet-merge.md](fleet-merge.md)) | `interrupt()` for human approval; LangSmith evaluators | **Out of scope**: an interrupt approves a step, not a merge |
| E10 | Separate forge accounts for author, reviewers, merger and recorder | Per-resource authorization on Agent Server | **Out of scope**: its auth governs who may call the server, not which identity acts on an external system |
| E11 | Immutable change record of every merge, by an account that took no part ([fleet-record.md](fleet-record.md)) | LangSmith traces every run | **Partial analogue**: a trace records what the agent did; it is not an independent witness of the merge |
| E12 | candidate-green: prove the merge result, not only the branch ([ADR-0002](adr/0002-candidate-green.md)) | none | **Out of scope**: a CI concern |
| E13 | Any runner at any seat; a reviewed deny-only policy, scoped by repo and path ([model-policy.md](model-policy.md)) | Router middleware; LLM Gateway model-access policy | **Partial**: gateway policy is per workspace or key, not per repository, path group or position |
| E14 | Usage-limit gates; bounded, recorded retry and resume of reviews and dispatches ([quota-gate.md](quota-gate.md)) | `RetryPolicy`, durable checkpoints, resume after a worker dies; gateway fallbacks | **LangGraph covers most of the mechanism**: eunomia's extra is resuming external sessions per PR head, with per-account gates and bounds |
| E15 | Owner-opened credits window, per-PR and monthly caps ([credits-window.md](credits-window.md)) | LLM Gateway spend policies | **Partial**: spend caps exist; the owner window and per-PR reservation do not |
| E16 | An agent stops on a question; an answer on the PR resumes it ([ADR-0027](adr/0027-an-implementer-may-stop-on-a-question-and-an-answer-resumes-it.md)) | `interrupt()` and `Command(resume=…)` | **Covered (in-graph)**: same pattern; eunomia's version listens to a forge comment |
| E17 | Secret guard: block reads of credential paths; scan transcripts for leaks ([secret-guard.md](secret-guard.md)) | Sandbox auth proxy keeps secrets out of the sandbox | **Partial, different layer**: LangSmith protects its sandbox; eunomia guards sessions on real hosts |
| E18 | Implementer sandbox: a fixed tool set and no MCP servers ship; the OS sandbox that limits the shell's network is written but off ([implementer-sandbox.md](implementer-sandbox.md)) | LangSmith Sandboxes; shell execution policies | **Covered, and more mature**: a managed product against a local profile whose network half is off |
| E19 | Passive fleet history from session transcripts ([fleet-history.md](fleet-history.md)) | LangSmith tracing | **LangGraph ahead**: a product with UI, search and evals |
| E20 | Event log, and a watchdog that pages a person ([mopsus.md](mopsus.md)) | Webhooks, run status, LangSmith monitoring | **Partial**: monitors runs, not leases or forge state |
| E21 | Deploys from reviewed manifests; root installs only from protected `main` ([deploy.md](deploy.md)) | Agent Server deploys the graph | **Out of scope**: eunomia deploys the fleet's services |
| E22 | Only an ADR binds, and a rule that matters carries a check ([ADR-0010](adr/0010-a-document-binds-only-if-something-holds-it-true.md)) | none | **Out of scope**: an engineering-governance practice |

## Pros and cons, row by row

"LangGraph" here means LangGraph plus the LangSmith products around it. Where a row is out of
its scope, its columns say what using LangGraph for it would cost.

Costs that apply to eunomia across the board: its state is flat files plus a SQLite mirror;
recovery is written case by case, one ADR per class of stop; it runs only on macOS under
launchd against one self-hosted forge; it has one owner; and on 2026-12-03, 372 of the 933
dispatches with a recorded start had failed. Costs that apply to LangGraph across the board:
a retried or resumed node re-runs from the top, so external side effects are at-least-once
and must be made idempotent by you; it has no lock on anything outside its own threads; the
LLM Gateway and Tool Gateway are beta; and the concurrency controls (one run per thread,
double texting) exist only in the hosted Agent Server.

| Row | LangGraph: pro | LangGraph: con | eunomia: pro | eunomia: con |
|---|---|---|---|---|
| E1 Leases | The run lease and one-run-per-thread rule come for free | Covers only its own threads; a branch, path or simulator needs your own lock service | Any shared thing can be leased, with heartbeat and checked takeover | Flat files under `flock` on one host; takeover is deliberately manual |
| E2 Serial writer | Per-thread serialization, no code | Does not extend to `main`, a vault or deploys | Every contended external resource has exactly one writer | Each serial writer is a separate program to build, run and keep alive |
| E3 Worktree and SHA reads | Managed, isolated filesystems | No git model: nothing stops an agent reviewing the wrong branch | A worktree per lease and reads by SHA closed a real wrong-branch review | Worktrees cost disk and clean-up; the rule holds only where tools obey it |
| E4 Merge is ignition | Cron, webhooks and the runs API make triggers easy | "Approved" would be a flag in your app, not a fact on the forge | Approval is reachability on `main`: reviewed, versioned, impossible to set by hand | A one-line change still needs a plan PR and a merge |
| E5 Scheduling | A task queue with priority and enqueue semantics | No notion of file overlap, dependencies on `main`, or per-vendor usage limits | Holds work on overlapping paths, unmet dependencies, closed quota gates and policy | Hand-built scheduler; the ROADMAP baseline counts 4 of 30 merged plans with no accounted state |
| E6 Feature plans | No plan format to adopt or maintain | Nothing carries "which local patterns don't apply" to a fresh agent | A plan's Boundaries section answered a measured failure | Plans are heavy: 240 so far, written and reviewed before any code |
| E7 Review by PR kind | A conditional edge routes in a few lines | The kinds and rubrics are yours to build | A deploy change is never judged against a code rubric | More seats to configure; a mixed change must be split |
| E8 Black-box test lanes | A tester is just another node | Isolation from the implementer's view is up to you | Tests come from a contract, written by a model granted nothing | A second model run and PR per plan: more cost, more to fail |
| E9 Two reviewers and a merge program | `interrupt()` gives a clean human approval at any step | No forge, approvals or merge gate | Twelve forge-state checks every 60 s; refuses changes to its own enforcement files | Review is the main failure point: 148 of the 372 failed dispatches failed in the review path |
| E10 Role identities | Agent Server auth controls who may call it | Not about which identity acts on an external system | The author can never approve or merge, enforced by the forge, not by prompts | Several agent accounts and their tokens to provision and rotate |
| E11 Merge witness | Every run traced with no extra work | A trace says what the agent did, not who approved and merged | An immutable record per merge, by an account with no other role | Same forge as what it witnesses, so no protection against the forge admin |
| E12 candidate-green | none | Out of scope | Proves the merged result when the forge publishes no merge ref | An extra build per PR on a self-hosted runner |
| E13 Any runner, any seat | Router middleware and gateway rules exist and are hosted | Scoped to a workspace or key; gateway is beta | A seat moves vendor with a config change; deny-only policy is reviewed like code | Two policy schemas coexist and the shipped file has no deny rules yet |
| E14 Retry and resume | Checkpoints plus `RetryPolicy` resume any graph generically | At-least-once side effects; with `exit` durability a crash mid-run leaves nothing to resume | Each recovery is bounded, recorded and keyed to a PR head and a quota gate | Seven ADRs (0012, 0016, 0018, 0021, 0028, 0030, 0033) each add one class of automated restart, and ADR-0027 resumes on a person's answer (E16); any other stop waits for a person |
| E15 Credits window | Gateway spend policies cap cost centrally | Beta; no per-PR reservation or owner window | Paid credits flow only inside a window the owner opened | A cooperative guard, not a security boundary ([ADR-0023](adr/0023-a-fable-review-may-bill-api-credits-inside-an-owner-window.md)) |
| E16 Questions | `interrupt()` keeps full state and resumes at the same line | Nothing ties the answer to a PR thread | Question and answer live on the PR, where reviewers see them | Rare so far (5 answers in the event log); turnaround is a forge round-trip |
| E17 Secret guard | The sandbox never holds the secret | Protects only workloads inside its sandbox | Guards real sessions on real hosts, before the read and after in the transcript | Prevention is a hook on known credential paths; anything else is caught by detection plus rotation |
| E18 Sandbox | Managed sandboxes, shell execution policies | A hosted dependency for every code-running step | Fits the tools and network the implementer needs | The fixed tool set and no-MCP flags ship; the OS sandbox that bounds the shell's network is off |
| E19 History and tracing | Tracing UI, search, datasets, online evals, annotation queues | Traces go to a hosted product unless self-hosted | Ingests every session with no opt-in, any vendor | No evals, and no live view: the phase table lags the run log by 120 s |
| E20 Events and watchdog | Webhooks on run completion, run status API | Knows runs, not leases or forge state | Event log of everything the fleet did; a brief per failure | Pages instead of fixing: the ROADMAP baseline is about 135 pages a day against a target of 24 |
| E21 Deploys | Deploys and scales the graph | Only the graph, not the services around it | Every service deploys from a reviewed manifest with health-check rollback | One provider; the deploy paths are eunomia's own code |
| E22 Enforced ADRs | none | Out of scope | Stops agents designing around rules that no longer hold | 34 ADRs and many amendments to follow |

## Where LangGraph is ahead

- **In-graph state and durable execution.** Typed state with reducers, per-step checkpoints,
  replay and fork. Several of eunomia's recovery ADRs rebuild, case by case, the resume a
  checkpointer gives a graph for free. That is the price of governing processes it does not
  own.
- **Streaming.** eunomia streams nothing; it observes sessions through transcripts after the
  fact.
- **Tracing and evals.** LangSmith has datasets, online evaluators and annotation queues.
  eunomia records thousands of reviews, with verdicts and token use, and has nothing that
  says whether a reviewer was right.
- **Human-in-the-loop ergonomics.** `interrupt()` pauses at any line with state intact;
  eunomia's equivalent is a forge comment and a resume request.
- **Productization.** Hosted, multi-tenant, authenticated, documented and supported.
  eunomia is single-owner, macOS and launchd, built around one self-hosted forge.

## Where eunomia is ahead

Everything that happens between agents and outside a graph: who holds which branch and
paths, which identity may approve or merge, proving the merged result, witnessing the merge,
and holding work for one vendor's usage limit while other vendors keep going.

## How they fit together

An eunomia lane could run a LangGraph graph as its implementer (plan, code, test,
self-check, with checkpoints and LangSmith traces), and eunomia would still own the lease,
the review seats, the merge and the record. The framework handles the agent; eunomia
handles the repositories, approvals and audit trail around it.

## What to add to eunomia next

Ranked by how much each one closes a measured gap. "Build" means eunomia code; "adopt" means
use LangGraph or LangSmith for it.

### 1. Real-time plan progress in Intakeapp, by push (build)

**Gap.** Intakeapp learns plan state only by asking. It talks only to intakebot, the fleet's API
gateway, refreshes its filings list when opened or pulled (`FilingsView.swift`), and follows a
job by polling `GET /v1/jobs/{id}` no more than once every 10 seconds (`pollFloor` in
`TechnicalPlanModel.swift`). intakebot's API contract says v1 is polling, with no websockets, and
push through angelia comes later (intakebot `docs/api/v1.md`). The only push Intakeapp gets today is
for owner questions (`PushRegistration.swift`). A review takes 15–25 minutes by intakebot's own
measurement, so polling is either slow or wasteful. *(Read 2026-12-04: `operator/intakeapp`
`ios/Intakeapp/` at `0673b43`, `operator/intakebot` at `450ec1b`.)*

**What exists to build on.**
- eunomia appends every fleet action to an append-only `events.jsonl` under a lock, from a
  closed set of event types ([SPEC.md](../SPEC.md) "Event record"; `bin/fleet-emit`). The
  orchestrator's run log carries finer phases, and its copy in `fleet.db` (`dispatch_phase`)
  lags it by 120 s ([dispatch-dataflow.md](dispatch-dataflow.md)).
- lynceus is a read-only service over `fleet.db` with polled routes and no streaming route.
- angelia already delivers APNs pushes. The orchestrator sends through it, and lynceus and
  intakebot register devices with it, so the app never holds an angelia credential.

**What a push path takes.** Push should be a nudge, and the read should stay a read:
1. A small tailer follows `events.jsonl` and the run log, and maps the plan events
   (`plan-dispatched`, `pr-opened`, `review-posted`, `plan-question`, `pr-merged`,
   `plan-failed`) to "plan X changed".
2. In the foreground: a server-sent events route in intakebot, carrying only
   `{plan id, event type, timestamp}`.
3. In the background: a silent or low-priority APNs push through angelia with the same three
   fields.
4. On either signal, Intakeapp re-reads the plan's state through the existing intakebot routes.
   The event never becomes the state.

**What must stay true.** The event log is awareness, not authority (SPEC.md Principle 3), so a
missed or duplicated push is harmless. Nothing secret is in events (Principle 6), and a phone
payload carries even less: ids and types, never plan text. lynceus stays read-only.

**Build or adopt.** Build. LangGraph's streaming covers runs it executes; these sessions are
not LangGraph runs.

### 2. Cut the dispatch failure rate, starting with the review path (build)

**Gap.** 372 of the 933 dispatches with a recorded start failed (40%), and the monthly count
is rising with volume (59 in September, 117 in October, 177 in November). Of the 372, 148
failed in the review path, not in the implementation; 67 ended with "no verified marked PR";
15 timed out. The ROADMAP's baseline for the week of 2026-11-04: 60 of 151 dispatches failed
and waited on someone, and about 135 pages a day.

**What already exists.** [ADR-0018](adr/0018-a-review-the-review-path-could-not-run-may-be-resumed.md)
lets mopsus resume a plan whose review dispatch failed while the repo's review-path probe also
failed, once the probe passes. [ADR-0033](adr/0033-an-interrupted-dispatch-with-an-open-pull-request-is-resumed.md)
widens that: mopsus classifies a failure by its reason (`_INTERRUPTION_RULES` in `bin/mopsus`),
`review-did-not-run` covers a failed review dispatch and `forge-unreadable` covers "no verified
marked PR" when the forge could not be read. Each resume is bounded per head and per PR.

The counts are dispatch rows, so recovered work still counts as failed. Of the 148
review-path failures, 60 have a later dispatch of the same plan that merged, whatever
restarted it; the other 88 have none, and they are the gap. (All three numbers from one
read-only pass over the `dispatch` table on 2026-12-04: a failed row whose `failure_reason`
says `review dispatch failed`, and a later `merged` row for the same repository and plan.)

**What to do.** Find out why those stayed failed: the resume bound, no matching rule, or never
resumed. Then fix the commonest cause, for example a canary for each reviewer runner before it
takes a seat (`bin/fleet-cli-canary` exists). Classify the "no marked PR" cases that
`forge-unreadable` does not match before writing a fix for them.

**Build or adopt.** Build. The causes are eunomia's own seams between orchestrator, review
dispatcher and runners.

### 3. One generic resume, instead of one rule per kind of stop (build, borrowing LangGraph's model)

**Gap.** Seven ADRs (0012, 0016, 0018, 0021, 0028, 0030, 0033) each permit a kind of
automated recovery; ADR-0033 made one of them a class that grows by a mopsus rule and a test
row rather than a new ADR. Anything else waits for a person by design. ROADMAP items B2 (the
fleet respawns a dead orchestrator itself) and B3 (a dead run holds nothing) have no plan yet.

**What to do.** A checkpoint per orchestrator phase (plan read, worktree ready, PR opened,
review round N, ready to merge) and an idempotency key per external write, so that recovery is
one rule: resume from the last checkpoint, within policy, a bounded number of times, decided
once in a single ADR. That is LangGraph's own pattern.

**Build or adopt.** Build it in eunomia, on LangGraph's design. Running the orchestrator as a
LangGraph graph with a Postgres checkpointer is worth a spike (port one phase and compare);
the hard part stays eunomia's, because the writes that must not happen twice are on the forge.

### 4. Evals for reviewers (adopt LangSmith, or build on fleet.db)

**Gap.** eunomia records 6,987 reviews by 23 model ids, with verdicts, token use and finding
counts, and nothing says whether a reviewer was right.
[ADR-0017](adr/0017-a-reviewer-change-proves-itself-by-replay.md) requires a reviewer change
to prove itself by replay, with no dataset or scorer behind it.

**What to do.** Turn merged PRs with known reverts or follow-up fixes into a labeled dataset,
and score each reviewer seat on it before the seat changes model.

**Build or adopt.** LangSmith's datasets, experiments and annotation queues fit, if sending
review text to a hosted product is acceptable, or self-host it. Otherwise build a thin scorer
over `fleet.db`, which already holds the inputs. This is where LangSmith is furthest ahead.

### 5. A live view of a running session (build, small)

**Gap.** The phone view reads `dispatch_phase`, 120 s behind the run log by design. Nothing
streams a running implementer's progress.

**What to do.** Extend item 1's tailer to the run log's phase lines, so a plan's phase
reaches Intakeapp and lynceus as it changes. Token-level streaming is not worth it: the owner
needs "which phase, is it stuck", not the text.

### 6. Turn on the implementer's OS sandbox (build)

**Gap.** The fixed tool set and the no-MCP flags ship, but the OS sandbox that limits an
implementer's shell to the forge, the vault and its model endpoint is written and off
([implementer-sandbox.md](implementer-sandbox.md)). The secret guard prevents only what its
hook recognises; the rest is detection plus rotation ([secret-guard.md](secret-guard.md)).

**What to do.** Meet the prerequisites its doc names in its "Measured, 2026-10-11 … the sandbox
ships DISABLED" section (filesystem write access for the store and `~/.ssh`, an egress path
for ssh :3022 and the loopback vault, and the DoD 4 fixture), then enable it one runner at a
time. The "two open levers" in that document are limits that remain after it is enabled, not
steps before it.

**Build or adopt.** Build. LangSmith Sandboxes would move coding sessions into a hosted
sandbox, a larger change than the gap.

**Not on the list:** replacing leases, the merge program or the change records with
LangGraph. Nothing in its docs covers them.

## Scale, measured

How much is behind the eunomia side of the comparison. Repository figures are from `main` at
`7ccb247`; fleet figures are from the fleet database ([fleet-db.md](fleet-db.md)), opened
read-only on 2026-12-03 while it was live, so its counts were still rising.

| Measure | Value | Source |
|---|---|---|
| History | first commit 2026-08-23; 2,414 commits (1,461 non-merge, 953 merge) on 92 of the 103 calendar days to 2026-12-03 | `git log`, `git rev-list --count [--no-merges\|--merges]` |
| Merged pull requests | 878 distinct PR numbers in merge-commit subjects | `git log --merges --format=%s` |
| Decisions and plans | 34 ADRs; 240 feature plans: 219 done, 4 ready, 3 draft, 14 abandoned | `docs/adr/0*.md`; `status:` of `plans/[0-9]*.md`, less `plans/0000-template.md` |
| Tests | 6,721 collected by pytest | `python3 -m pytest --collect-only -q tests` |
| Python | 65,204 non-blank lines of product code; 86,849 of tests | non-blank lines over `git ls-files` |
| Plan dispatches | 1,257 dispatch rows; 933 with a recorded start. Of those, 533 merged and 372 failed; the rest were released, closed or unfinished | `dispatch` table |
| Why dispatches failed | 148 of the 372 in the review path; 67 with no verified marked PR; 15 timeouts. By month: 59 (September), 117 (October), 177 (November) | `dispatch.failure_reason`, grouped |
| Reviews | 6,987 posted to the forge, by 23 distinct model ids | `review` table |
| Merged PRs, whole fleet | 2,985 across 37 repositories | `pull_request` table |
| Questions answered | 5 `question-answered` events | `event` table |

## Sources

**eunomia** (at `main`, `7ccb247`): `README.md`; `SPEC.md` v0.2 (Principles 1–6, Lease record,
Locking protocol, Heartbeat); `ROADMAP.md` v0.3 (definition of done and its 2026-11-04
baseline); `docs/faq.md`; `docs/adr/0001`–`0034`; the docs linked in the tables above; `bin/`
(`fleet-watch`, `orchestrator`, `fleet-merge`, `fleet-record`, `mopsus`, `fleet-secret-guard`).

**LangGraph and LangSmith**, read 2026-12-03 (`langgraph` 1.2.25 per
<https://pypi.org/project/langgraph/>):
- <https://docs.langchain.com/oss/python/langgraph/overview> (`langchain-ai.github.io/langgraph` redirects here)
- `/oss/python/langgraph/`: graph-api, use-subgraphs, functional-api, checkpointers,
  persistence, stores, use-time-travel, fault-tolerance, interrupts
- `/oss/python/langchain/`: multi-agent/index, multi-agent/handoffs, middleware/built-in, models
- `/langsmith/`: agent-server, agent-server-scale, double-texting, enqueue-concurrent,
  same-thread, cron-jobs, use-webhooks, auth, deploy-overview, deploy-to-self-hosted-overview,
  observability, evaluation-concepts, annotation-queues, engine, engine-recommendations,
  llm-gateway, llm-gateway-fallbacks, llm-gateway-coding-agents, tool-gateway-policies,
  sandboxes, sandbox-auth-proxy
- <https://github.com/langchain-ai/langgraph-supervisor-py> (README recommending tool-based
  supervisors)

**Not verified:** the date of the "LangSmith Deployment" rename (changelog only) and the
online-evaluator pages (index titles only).

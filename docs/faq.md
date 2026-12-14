# FAQ

*Questions people ask on first reading, answered briefly with links to where the detail
lives. The picture to keep in mind is [`diagrams/system-view.svg`](diagrams/system-view.svg):
many plans in flight at once, and a system deciding what may run.*

## What is eunomia, in one paragraph?

A control plane for a fleet of coding agents. People file work as **plan pull requests**.
Merging a plan is the approval. From there eunomia decides whether the plan may run yet:
its dependencies are done, nothing else running holds the same files, the models it needs
aren't at a usage limit, and the repo's model policy allows them. It then runs each plan in
its own lane, gets the result reviewed by independent reviewers (two on an `autonomous` repo), and merges it. A person
merges on a `critical` repo and a program merges on an `autonomous` one. Every step is
recorded, and anything that stalls is resumed or handed to a person.

It came out of a postmortem of thirteen concurrent sessions in which every failure happened
*between* sessions, not inside one ([SPEC.md](../SPEC.md)).

## How is this different from superpowers, or other in-session skill libraries?

[superpowers](https://github.com/obra/superpowers) is a library of skills for coding agents:
brainstorming, writing plans, subagent-driven development, TDD, code review, git worktrees,
finishing a branch. It is good, widely used, and it solves a different problem. The
comparison below is against its README as of 2026-11-20.

**They work at different layers.** superpowers shapes how *one agent works inside one
session*. eunomia coordinates *many sessions* so that they don't break each other, and it
says nothing about how an agent should think inside its lane. The two compose: a
superpowers-style method could run inside an eunomia lane.

| | superpowers | eunomia |
|---|---|---|
| **Where it lives** | Prompt text loaded into the agent's context by a session-start hook. No infrastructure. | Programs and state outside every session: a scheduler, a watchdog, an event log, a merge program. The forge is the source of truth. |
| **How a rule holds** | The agent is told the workflows are mandatory. Compliance depends on the model following them, and its README notes that some harnesses drop the instructions after context compaction. | A rule binds only if something mechanical holds it true ([ADR-0010](adr/0010-a-document-binds-only-if-something-holds-it-true.md)): plan lint, file claims, branch protection with two required approvals, and on an `autonomous` repo a merge program that never merges a pull request it authored or reviewed ([ADR-0019](adr/0019-on-an-autonomous-repo-the-plan-is-the-human-approval.md) §4). Some guards are cooperative by design: the pre-push hook refuses a push into files another session has claimed, but it lets a push through when it cannot check, and it has a named override ([SPEC.md](../SPEC.md), Principle 5). |
| **What a plan is** | A list of 2–5 minute tasks with exact paths and code, written and executed in the same session tree. It says what to do. | A feature-sized document, committed and reviewed as a pull request before any work starts. It must also say **which local patterns do not apply, and why** ([feature-plans.md](feature-plans.md)). |
| **Parallelism** | Subagents under one parent session, and a worktree per branch. | Independent sessions across hosts and models, each claiming the files it will touch. One serial writer per shared resource: main, the vault, deploys. |
| **Review** | A subagent reviews each task against the plan, then for quality. The parent decides whether a critical finding blocks. | One or two reviewer seats per repo, each on its own account; an `autonomous` repo needs two. Any model may hold a seat ([ADR-0024](adr/0024-no-review-requires-a-named-model.md)). Depth follows the plan's risk tier. Five rounds by default (a repo may allow up to ten), then a person. Reviews are metered, so usage limits and credit budgets are part of the design ([ADR-0016](adr/0016-a-review-stopped-by-a-usage-limit-may-be-retried-by-mopsus.md), [ADR-0023](adr/0023-a-fable-review-may-bill-api-credits-inside-an-owner-window.md)). |
| **When something fails** | Whatever is in git and the plan file. | An event log and heartbeats. Interrupted runs are resumed ([ADR-0033](adr/0033-an-interrupted-dispatch-with-an-open-pull-request-is-resumed.md)). Usage-limit stops are retried when the limit resets. A model that hits an ambiguity stops and asks on its pull request, and a person's answer resumes it ([ADR-0027](adr/0027-an-implementer-may-stop-on-a-question-and-an-answer-resumes-it.md)). |
| **Where the person is** | In the session: answering brainstorming questions, choosing merge, PR, keep or discard at the end. | At the plan merge. On an `autonomous` repo that is the only approval a person gives ([ADR-0019](adr/0019-on-an-autonomous-repo-the-plan-is-the-human-approval.md)). People answer questions and take escalations; they don't watch sessions. |
| **Cost to adopt** | Install a plugin. Runs on a dozen agent harnesses. | Real setup: a forge, scheduled services, a secrets vault, reviewer accounts. See "Can I run it?" below. |

**Where they agree:** write the plan before the code, work in an isolated checkout, verify
before claiming done, and review between steps.

**One finding cuts against a superpowers default.** Its subagent-driven mode gives each task
a fresh subagent. A controlled comparison here (same task, fresh session per step vs one
long session) found the fresh arm 32% cheaper but worse on quality. Its worst defect was
copying a pattern from a neighbouring file where the pattern was right into a place where
it was wrong. That is why an eunomia plan carries a **Boundaries** section: a fresh session
that lacks the reasoning behind a local pattern has only the pattern to go on
([feature-plans.md](feature-plans.md)). It is one task and one run per arm, so treat the
mechanism as shown and the magnitudes as indicative.

## How is this different from LangGraph, or other agent frameworks?

[LangGraph](https://docs.langchain.com/oss/python/langgraph/overview) is a runtime for
agents whose code and state it owns: a graph of steps, checkpointed per thread, resumable,
interruptible for human approval, traced in LangSmith and served by Agent Server. The
comparison below is against its docs as of 2026-12-03 (`langgraph` 1.2.25); the full
capability-by-capability table, with pros and cons per row, is in
[vs-langgraph.md](vs-langgraph.md).

**LangGraph coordinates the runs and state of graphs it executes. eunomia coordinates
external resources (branches, paths, merges, credentials, model quotas) that agents it does
not execute act on.** LangGraph is not single-process: Agent Server is a distributed queue
with a lease on each run and at most one run per thread. But every exclusion mechanism it
documents is scoped to its own threads, and for side effects outside the graph its guidance
is idempotency, not locking. The two compose: a LangGraph graph could be the implementer
inside an eunomia lane, with eunomia still owning the lease, the review seats, the merge and
the record.

| | LangGraph | eunomia |
|---|---|---|
| **What it runs** | The graph: its nodes, state and model calls. | Nothing inside a session. It schedules whole coding sessions (any vendor's CLI) and governs what they touch. |
| **Exclusion** | One run per thread and a lease per run, in Agent Server. Nothing outside its own threads. | Leases on branches, file paths, simulators and services, with heartbeats and explicit takeover ([takeover.md](takeover.md)). One serial writer each for `main`, the vault and deploys. |
| **State and recovery** | Typed state checkpointed every step; replay, fork, and generic resume after a crash. Side effects are at-least-once. | Flat files, an event log and a SQLite mirror. Recovery is bounded and recorded, one ADR per class of stop ([ADR-0033](adr/0033-an-interrupted-dispatch-with-an-open-pull-request-is-resumed.md)); anything else waits for a person. |
| **Approval** | `interrupt()` pauses any step for a person and resumes with state intact. | Merging the plan is the approval ([ADR-0019](adr/0019-on-an-autonomous-repo-the-plan-is-the-human-approval.md)). A question mid-run is asked on the PR ([ADR-0027](adr/0027-an-implementer-may-stop-on-a-question-and-an-answer-resumes-it.md)). |
| **Review and merge** | No forge, review or merge workflow. | Review routed by kind of change, independent reviewers on separate accounts, a merge program that re-checks forge state, and an immutable record of every merge ([fleet-merge.md](fleet-merge.md), [fleet-record.md](fleet-record.md)). |
| **Model policy and spend** | Router and fallback middleware; the LLM Gateway (beta) sets model-access and spend policy per workspace or key. | Any runner at any seat; a reviewed deny-only policy scoped by repo and path ([model-policy.md](model-policy.md)); usage-limit gates per account ([quota-gate.md](quota-gate.md)). |
| **Observability** | Streaming, LangSmith tracing, datasets, online evals and annotation queues. | Transcripts ingested after the fact ([fleet-history.md](fleet-history.md)); no streaming and no evaluation of whether a reviewer was right. |
| **Cost to adopt** | A Python library, plus a hosted or self-hosted server. Documented and supported. | Real setup: a forge, scheduled services, a secrets vault, reviewer accounts. See "Can I run it?" below. |

**Where LangGraph is ahead:** durable execution, streaming, tracing and evals, and the
ergonomics of pausing for a person. Several eunomia recovery ADRs rebuild, one case at a time,
the resume a checkpointer gives a graph for free. That is the price of governing processes
eunomia does not own.

**What does not depend on the framework:** nothing in eunomia assumes one vendor's agent.
Any runner may hold any position, and a model's provenance is recorded, not used as a gate
([ADR-0026](adr/0026-any-runner-may-hold-any-position.md)).

## Isn't this just CI and a merge queue?

CI and a merge queue judge a change after it exists. eunomia acts earlier and wider: it
decides which work may be *attempted*, by which models, without colliding with other
work in flight. Then it carries the attempt through review and merge. CI is one of the
inputs it reads. A red build holds a merge, and the merge program re-checks every
condition from forge state each time it runs ([fleet-merge.md](fleet-merge.md)).

## What stops two agents from colliding?

A plan lists the paths it will change, and those become a claim held while it runs. A plan
whose paths overlap work in flight waits until that work merges or closes. A plan also names what it `depends_on`, and
nothing runs until those are satisfied on `main`
([plan-dependencies.md](plan-dependencies.md)). Things only one writer may touch, such as
`main` itself, the vault and deploys, each have exactly one writer
([SPEC.md](../SPEC.md), Principle 1).

## Where does a person stay in the loop?

- **Every plan.** Merging a plan is the go signal, and nothing else schedules work
  ([plan-dispatch.md](plan-dispatch.md)).
- **Every merge on a `critical` repo.** Every repo is `critical` until someone marks it
  `autonomous`, and no single command marks them all ([autonomy.md](autonomy.md)).
- **Questions and escalations.** A model that hits an ambiguity, or a review that runs out
  of rounds, stops and waits for a person.

Architecture decisions are ADRs, and an ADR is accepted by a person merging it.

## Why are plans pull requests?

Because then a plan gets the same treatment as code. It is reviewed, versioned and merged by
a person. Whether a plan is approved is then a fact on the forge ("is it reachable on
`main`?"), not a flag someone could set. A `ready` plan on an unmerged branch is invisible
to the scheduler by design.

## Can I run it?

Not in thirty minutes. The public repository is a cut of a private one that runs a real
fleet every day, and it is shaped by that fleet: macOS hosts under launchd, a self-hosted
Forgejo, a self-hosted CI runner. Read [SPEC.md](../SPEC.md) and the ADRs first. The
[plan template](../plans/0000-template.md) is the quickest way to tell whether the approach
suits you.

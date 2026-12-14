# Deferred review findings

An approval can carry MEDIUM and LOW findings that do not block the merge. Those
are filed as an issue titled `Follow-ups from review of #N`, and left there.
Measured 2026-09-25: about 280 of them open across the fleet repos, about 650
unchecked items, some already fixed, some about code that no longer exists.
`bin/fleet-followups` (plan 0083) is the periodic pass that looks at them, and
the owner decides each one.

## Lifecycle

1. **Filed** by talos's `file-followups.py`, as the implementer account, when a
   review approves with findings below the repo's review bar (`docs/review-bar.md`).
   Later reviews of the same PR append a `### Reviewed …` comment.
2. **Triaged** by `fleet-followups triage`, on a per-repo timer
   (`config/followups.conf`, hours; `-1` is off and is every repo's default).
   The unit (`launchd/org.eunomia.fleet-followups.plist`) fires hourly. Every
   run reads every ENABLED repo's issues and comments, to act on any pending
   decision (plan 0241 D3) — only a FRESH triage session is withheld until a
   repo's own interval has elapsed. With every repo off it reads nothing from
   the forge, so installing the unit spends nothing until a repo is switched
   on. One comment per issue: for each unchecked item, `holds`, `gone` or
   `unclear`, with the evidence; the `main` SHA and the runner; a
   recommendation.
3. **Decided** by the owner, with a verb. Nothing is ticked, edited or closed
   before that. A `gone` is a claim; `close` is the decision.

## What a run does

Only issues whose title is `Follow-ups from review of #N` **and** whose author is
an implementer account, in a repo listed in `config/repos.conf`. Any other issue
is not touched and not read.

Every current decision is acted on first, for every repo whose timer is not
off — whether or not that repo's OWN triage timer happens to be due this run
(plan 0241 D3) — and an issue acted on is not triaged in the same run. Then,
among the repos whose timer IS due, up to `followup_triage_batch` issues are
chosen, in three tiers:

1. never triaged, oldest first (an issue whose triage failed sorts after fresh ones,
   so one that fails every run cannot starve the rest);
2. a `### Reviewed` section from the implementer appended since the last triage;
3. a triage older than 30 days.

Re-triage of an unchanged issue never displaces a first triage. The tiers read
comment order, never `updated_at`, which moves on every comment, the owner's
`keep` included.

Per issue, one read-only session runs. For a Claude-harnessed runner, it runs on a
fresh shallow checkout of `<repo>@main` under ADR-0005's reader vector: an empty
temp cwd outside any repository,
`--add-dir <checkout>`, `--restricted`, `--tools Read,Grep,Glob`,
`--strict-mcp-config`, a hooks-only `--settings` string re-applying
`fleet-secret-guard`, and no `CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD`. There
is no shell and no network.

The runner is the repo's `followup_triage` seat (plan 0186), a `bin/fleet-models`
position resolved per repo — `fleet-models set <repo> followup_triage <runner>` —
independent of `mediator` and every other seat. Priority, highest first: an
explicit override passed in-process (a test seam), then `FLEET_FOLLOWUP_RUNNER`
(kept as the operator's escape hatch, sitting above the seat the same way
`EUNOMIA_IMPL_RUNNER` sits above `implementer`), then the seat itself, then this
program's own prior default, `sub-sonnet` — so an installation that configures
neither behaves exactly as it did before the seat existed. A local runner is
refused outright.

A non-Claude runner is Claude's reader vector (above) only if it is Claude —
otherwise it runs through operator/talos's own confined harness instead, never
a second sandbox built here (plan 0185 tried that for `mediator` and was
reverted when review found its confinement unmeasured; tracked on eunomia
#1271). A codex, muse or antigravity runner is allowed only when talos's own
`repo_access_state(<harness>)` — the state `dispatch-review.py` computes from
the owner's filed probe evidence against the installed wrapper, profile,
broker and CLI (talos `reviewer-uid/README.md` §10) — reports "ok". With no
evidence filed for that harness yet, or evidence that is filed but does not
match what is installed, the runner is refused with the reason named above:
no fallback to a Claude runner, and no silent change-only downgrade. A harness
becomes eligible only by the owner running talos's probe for it
(`probe-repo-access.py`) and filing and installing its evidence
(`reviewer-facts/repo-access-evidence.json`); as of plan 0256, no harness has
done so. Once one is eligible, the triage sends one job — the same prompt, the
same JSON-verdict parsing, the same batch and failure handling as a Claude
session — through talos's `review_subscription_ordinal`, over a full checkout
placed where talos's wrapper accepts one; `fleet-followups` logs the harness
it selected, and nothing from the prompt, the issue or a token.

A Claude session authenticates with the vault's Claude token, fetched lazily —
the first time a picked repo actually resolves to a Claude-harnessed runner, so
a batch that picks only codex/muse/antigravity repos never fetches it — through
`bin/orchestrator`'s `claude_token()` (`FLEET_CLAUDE_TOKEN_CMD`, plan 0116) and
put only in the child's environment. There is no Keychain fallback: a failed
fetch stops the run before any further Claude session, and no issue is marked
as failed for it. A codex/muse/antigravity session carries no such token: it
authenticates as whatever account talos's reviewer-uid wrapper already runs
as. A session that fails for any other reason — a timeout, an authentication
error, a crash — has that reason, not just "no output", in `followups.log`.

## What the wrapper checks

The model's output is checked, not believed.

- Unparseable output or a missing item: a `triage failed` comment, no verdicts,
  a retry next run.
- Every `holds` and `gone` needs evidence found in the checkout: the cited
  `path:line` with at most 3 quoted lines that appear at that path within a few
  lines of the cited line. The comment shows the lines as they are in the
  checkout.
- A `gone` may instead say `absent: <path>`, which holds only if the path is not
  in the checkout **and** existed at the head commit of the PR the issue was
  filed from (`git cat-file -e <head>:<path>` after fetching `refs/pull/N/head`).
  A path that never existed proves nothing.
- Anything that fails its check becomes `unclear`, and the comment says so.

Recommendation: **close** when every item is `gone`, else **fix** when any item
`holds`, else **review**. The comment is written from a template; model prose is
never posted.

## Verbs and decisions (plan 0241)

A decision is `close`, `keep` or `fix`, and it can arrive two ways:

- **A comment**, read exactly as before: a top-level comment newer than the
  latest triage comment, from `FLEET_OPERATOR_UID` only (unset disables every
  verb). A verb is a **whole line**: the word, optionally in backticks.
  `close` inside a sentence is not `close`; a signature line Minos appends
  after it does not matter. Two different verbs in one comment: none acts,
  and the next triage says so. Only the newest such comment is read each run.
- **`POST /api/v1/followup-decisions`** on `fleet-depsd` (Lynceus's own
  path) — see `docs/depsd.md`.

Each decision is an **event**, identified by the comment's id or the POST's
`request_id`, recorded in `followup_decision_change` and never re-applied.
The event with the latest `decided_at` wins and becomes the issue's current
decision, whatever its source or verb — an API decision can override a
comment, and a later comment can override an API decision, by timestamp
alone. On an exact tie an API event wins (a tap in the app is the more
deliberate act); two comments tie-break on comment id, two API events on
`fleet-depsd`'s own receipt time and then `request_id`.

| verb | effect |
|---|---|
| `close` | ticks every item marked `gone`, comments once, closes the issue |
| `keep` | comments once; the issue is looked at again after 30 days unless decided again sooner |
| `fix` | records the decision; filing a plan automatically is not built yet (a later plan) |

Every act is **idempotent, checked on the forge**: each comment this program
posts for a decision carries a hidden marker
(`<!-- followup-decision:<source>:<source_ref> -->`); before posting, the run
checks whether that marker is already on the issue, from the fleet's own
posting account, and if so marks the event acted without posting again. A
**close is final**: once an issue is closed — by this program, by hand, or by
a PR keyword — every decision on it (even a `keep`) is marked acted with
nothing posted, and this program never reopens it. A `close` decided before
the issue's latest hand-reopen is history only. A failed act is retried on
the next run; after 3 failures it pages once and stops retrying until a new
decision resets the count.

`fleet-followups agreement [--repo R] [--json]` reports, from
`followup_decision_change`, how often the owner's decision agreed with the
triage's own verdict counts. Read-only: a missing database is reported, never
created.

## The budget

`fleet-config set followup_triage_batch <0..50>` (default 10; `0` pauses the job,
and a paused run reads nothing from the forge). Each issue is a model session:
about 280 issues at 10 a day drain in about four weeks. Raise it only once the
verdicts have earned it (plan 0083 §5: record, for 20 `gone` and 20 `holds`
verdicts, whether the owner's decision agreed, and the per-issue token cost
from `followups.log`).

## Storage (plan 0241)

Every triage's items are stamped into `followup_item` (`repo`, `issue`,
`item_key` — the SHA-256 of the item's text after its checkbox and
`**HIGH**`/`**MEDIUM**`/`**LOW**` marker — `severity`, `verdict`, `evidence`,
`current`). An issue triaged before this plan shipped, or whose stamping
otherwise failed, is backfilled from its latest triage comment's own table,
with no model session, the first run that finds it with no `current` rows.
`followup_issue` tracks each issue's forge state (`open`/`closed`) and the
pull request it reviews. See `docs/fleet-db.md` for the full schema and
`docs/depsd.md` for the GET/POST routes these tables back.

## Events and page

`followup-triaged` (issue, sha, counts, recommendation) and `followup-closed`
(issue, verb author), both in SPEC.md. One page per run that triaged anything:
`follow-ups: N triaged — C close, F fix, R review`. A decision whose act has
failed 3 times in a row pages separately, once, naming the verb and the
issue.

## Cost of a run

One issue-list read per enabled repo, plus one issue-comment read per matching
issue, EVERY run — not only when a repo's own triage timer is due, since
acting on decisions (plan 0241 D3) happens every hour regardless. That is
roughly 280 issues × 24 runs/day against the LAN forge, about 24× what it was
before this plan (when only the repos due that run were read).

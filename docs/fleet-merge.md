# `fleet-merge` — mergebot's merge (plan 0108, ADR-0019 §4)

`bin/fleet-merge once` merges, as `mergebot`, the two kinds of PR ADR-0019 §4
allows on an **autonomous** repository: a `src` PR under a live plan, and that
plan's `tests` PR. It is a program, not a model: every check reads forge or
file state, so any merge can be explained by re-running the checks. The
launchd unit `org.eunomia.fleet-merge` runs it every 60 seconds.

The token is `FLEET_MERGE_TOKEN_CMD` (default `~/bin/fetch-forgejo-mergebot-token.sh`),
with no fallback. `GET /user` must return the `agent_merger` login or the run
refuses, merges nothing and pages.

## A `src` PR: twelve checks, in this order

The first failure is the one reported — except check 4, which does not stop
evaluation; see below.

1. `fleet-config get autonomy --repo <r>` is `autonomous`. A read failure
   stops the repository and pages. A `critical` repository is not touched at
   all, not even to log.
2. The base is `main`; the body has exactly one line-anchored `Plan: <id>`
   (a longer id never satisfies a shorter one); `plans/<id>.md` is at
   `status: ready` on `main`. A spent (`done`) plan authorises nothing.
3. Under `plans/**` the PR changes at most `plans/<id>.md`, with no rename,
   and that file differs between base and head only in the front-matter
   `status:` line, `ready` to `done`. Compared by content, since the file
   list carries no patch.
4. Nothing under `docs/adr/**` or `tests/lane/**`, and none of the files in
   `ENFORCING` (a constant in `bin/fleet-merge`): the merger itself,
   `fleet-deps`, `fleet-watch`, `fleet-depsd`, `fleetlib.py`, `fleetforge.py`,
   `fleet-config`, `fleet-install-hooks`, `fleet-secret-guard`,
   `config/secret-patterns.conf`, the model policy
   (`config/model-policy.json`), the vendored catalog
   (`config/model-catalog.json`) and its pin (`config/model-catalog.pin.json`),
   `fleet-models` and `fleet-style`, and all three launchd units. The last
   five are ADR-0031 §7's: a change to the policy, the catalog, its pin, or
   either reader check 4b judges them with — `fleet-models.critical_globs`
   and `fleet-style.match` — can loosen the gate as surely as a change to any
   other enforcing file. A hit here does **not** stop evaluation (plan 0214):
   checks 5–10 still run.
   If one of them fails, that is the refusal reported, as if check 4 had
   never fired. If every one of them holds, the PR is refused at check 4
   anyway — ADR-0019 §4 reserves this merge for the owner — but that refusal
   also pages him once per PR head (see "The owner's page", below).
4b. Nothing under a `critical: true` repository group's paths in the model
   policy (`config/model-policy.json`, read from this checkout, never the
   PR's) for this repository — ADR-0031 §6: this is a *different* reserved
   path than check 4's, and, unlike check 4, a hit here stops evaluation
   immediately and never pages the owner (plan 0201). A whole-repository
   critical group (no `paths` key) refuses every `src` PR there. A policy or
   catalog that cannot be read (bad JSON, an unknown key, a catalog sha256
   that no longer matches its pin) is undecidable, not "no critical paths":
   the pass pages and merges nothing.
5. The author is none of the `agent_merger`, `reviewer` or `second_reviewer`
   accounts (from the role table, plan 0106).
6. The `reviewer` and `second_reviewer` accounts (two different accounts) each
   have a latest submitted review at the head that is `APPROVED`, not stale
   and not dismissed. A later non-approving review from either on the head
   blocks.
7. The latest `eunomia/deps` status on the head is `success` and was created
   by the `agent_merger` account.
8. Every context required on `main` other than `eunomia/deps` is `success` at
   the head. A missing one is not green, and a `main` that requires no CI
   context at all is refused: CI cannot be "green" on nothing. In a
   repository whose `main` requires `eunomia/deps` and `eunomia/meeting`
   (the two the hosttools owner script writes once a repository has
   switched off CI contexts, "Making a repository autonomous", below),
   `eunomia/meeting` is what this part of the rule asks of an implementation
   PR too — `fleet-deps` posts it, as `success`, on every open PR (not only
   lane PRs; `docs/deps-status.md`).

   **The named-contexts rule (plan 0233 D1), for a `src` PR only:** when the
   repository's own `main_tests_contexts` row is set (`fleet-config get
   main_tests_contexts --repo <r> --json`, the same way check 1 reads
   `autonomy`), every `|`-separated prefix in it must match at least one
   context on the head (`startswith`), and every context any prefix matches
   must be `success` there, taking the latest status per context. A prefix
   with no match refuses `8 ci: no context for <prefix>`; a matched context
   that is not `success` refuses `8 ci: <context> is <state>` — a cancelled
   run posts `failure`, and is read as `failure` here, never as passing:
   merging is irreversible. A `fleet-config` read that fails outright (a
   non-zero exit, or output that will not parse as JSON) is undecidable, not
   a refusal — a database that does not exist at all, though, reads as "no
   row", the same as an existing database with none, since checking for it
   is how `bin/fleet-watch`'s own reader of this key already tells the two
   apart (`repo_tests_prefixes`, plan 0227 D2). No row at all leaves this
   part of check 8 exactly as it was before this plan: `decide_tests` (a
   `tests` PR) never reads this key, because a lane head never carries CI
   (gate 7) — its CI gate is `eunomia/meeting` alone, which is the run of its
   own files.

   **Order, an owner step, once this plan and plan 0228 are both built:** 1)
   `fleet-config set main_tests_contexts <prefixes> --repo <r>`; 2) the
   hosttools owner script that drops CI contexts from `main` and leaves it
   requiring only `eunomia/deps` and `eunomia/meeting`. Doing this before
   either plan is built, or before setting the key, would let an
   implementation merge with no CI having run on its head.

   `main_tests_contexts` is one key with two readers. `bin/fleet-watch` reads
   it for `main`'s own health (plan 0227). Once this plan is built, setting
   it on an autonomous repository also adds this merge gate: mergebot refuses
   every implementation PR whose head lacks a matching context for one of
   its prefixes. A prefix whose workflow runs on `main` only — never on an
   implementation branch — then blocks every such merge with `8 ci: no
   context for <prefix>`. So before setting the key on an autonomous
   repository, confirm each prefix at the head of a recent implementation
   PR, not only on `main`.
9. `fleet-meet`'s findings document for this plan and head
   (`<work root>/meetings/<plan>/<head-sha12>/findings.json`) exists, validates
   against `config/meeting-findings.schema.json`, names this repo, plan, PR and
   head, records at least one test, every test `pass`, and `all_passed` true.
   A `fail`, `error`, `skip`, a missing document or another head's all refuse
   — **unless every non-pass test is discharged** (plan 0231, ADR-0006 §8's
   amendment).

   Discharge is only reached once the findings document, taken as a whole,
   leaves non-pass tests as the one remaining problem: a `not_run` lane
   (never dispatched) or a lane whose `run.outcome` is not `"ran"` (timeout,
   collection-error, refused) refuses outright, before any test is read,
   because such a lane contributes no entries that a per-test discharge could
   ever see — a lane the mediator could not run is a different failure than a
   lane whose tests failed, and the first can never excuse the second. Only
   once every lane ran does discharge read `triage.json` beside the findings
   document, passing only when all five hold:
   1. `triage.json` exists and parses; its `findings_digest` is the sha256 of
      the exact `findings.json` bytes this check just read; its `impl_sha`,
      `plan` and `repo` match; its `failure` is null.
   2. Every non-pass test (by lane runner and test id) appears in exactly one
      `dispositions[].tests` entry for that runner, classed `test-harness-gap`
      — read from `dispositions`, never from the triager's raw output: that is
      the record `fleet-triage` already turned every unverified item into
      `undetermined` in. Any other class, a missing test, or a test appearing
      in more than one disposition all refuse, naming the test.
   3. Every disposition that carries such a test has `action: "close"` and
      `closed: true`, and its `pr` is an integer — a malformed `triage.json`
      with a non-integer `pr` refuses by name rather than reaching the sort
      over lane PR numbers below, where a mixed-type set would raise.
   4. Each such lane's PR, read fresh from the forge, is closed and not
      merged right now — a person reopening it disputes the ruling.
   5. At least one test in the findings is `pass`: a lane every one of whose
      tests was a test fault never exercised the code at all.

   On a pass with at least one test discharged, the merge log line is
   `merged (check 9: <k> lane tests discharged as test-harness-gap)` rather
   than `merged (all checks hold)`. A refusal that falls through to discharge
   and still fails names the findings mismatch and the first of the five
   conditions that failed, for example `9 integration tests: 6 of 11 tests
   are not pass; triage: test 't5' is undetermined`. Every distinct refusal
   this check can raise — including each of the five discharge conditions —
   carries its own `kind`, so a refusal whose reason changes at the same head
   (a `triage.json` that newly appears, a test reclassified, a lane reopened)
   is logged again rather than folded into one dedup stamp for all of
   check 9.
10. Forgejo reports the PR `mergeable`.
11. `main` state (plan 0228 D1, plan 0230 D2): `bin/fleet-watch`'s record for
    this repository, read once per repository per pass before any PR is
    looked at, is usable (parses as an object, `written_at` at most ten
    minutes old) and its `tip` equals `main`'s current tip — read fresh here,
    the last forge read before the merge call. The record's `state` must
    then be `green` or `none`, and a `green` record's `provisional` must not
    be `true`:

    | record | reason reported | pages |
    |---|---|---|
    | `red` | `main is red at <sha8>: <failing contexts>` | no |
    | `running` | `main's tests are still running at <sha8>` | no |
    | `unknown` | `main's test state is unknown` | no |
    | `green`, `provisional: true` | `main's state is provisional: fleet-watch has not read the new tip's own tests yet` | no |
    | `tip` is not `main`'s tip | `main moved to <tip8>; its state is not read yet` | no |
    | not usable | `main's test state is not readable (<which>)` | once per repository per episode, and only once a PR actually reaches this check while the record stays unusable |

    `provisional` is read only for `green`: `bin/fleet-watch` marks `green`
    or `red` as `provisional` while its tip is younger than five minutes and
    the state it decided is actually an ancestor's, not the tip's own
    (plan 0230 D1); a missing field — every record written before
    `fleet-watch` restarts itself onto this plan's code — reads as `false`,
    never as a refusal.

    A record's own `tip` is null only when `fleet-watch`'s branch read
    itself failed (its `state` is then `unknown` too); that is reported as
    `unknown`, not as a moved tip. `none` never holds (plan 0144 D1: it
    pages nothing and holds nothing). At most one PR merges per repository
    per pass: once one merges, `main`'s tip moves, and every other PR there
    is refused at check 11 with the "main moved" reason until the next pass
    re-reads the record.

    **Closed gap (issue #1182, review 8591 on PR #1532):** the record's `tip`
    matching `main`'s current tip used to not be proof that the tip's own
    tests ran. `fleet-watch`'s walk could record `green` for a tip whose
    newest commit carried no tests context yet (a push read in its first
    few seconds) or none at all (a plan-only commit), inheriting an older
    ancestor's result as `sha` — check 11 read only `tip`, `state` and
    `failing`, never `sha`, so it passed on that inherited `green` exactly
    as on one decided at the tip itself. An own-merge guard that held a
    `green` until `sha` caught up to a merge mergebot made itself was built
    and then dropped: `fleet-watch` could cache a tip as settled on a stale
    `sha` and never re-walk it on its own, so the guard could hold forever
    with no page. Plan 0230 closes the actual gap in `fleet-watch`, by
    marking such an inherited result `provisional` while its tip is younger
    than five minutes and re-reading it on every call instead of settling
    on it, and this check refuses a provisional `green` (table above).
    A tests context that first appears on the tip *after* that five-minute
    window is still missed until `main` moves by some other means
    (issue #1524's first LOW, open).

A `critical: true` repository group never makes a repository itself
autonomous, or less critical: check 1 is unchanged and runs first, and a
critical repository is still not touched at all, not even to log, whatever
its groups say — and no `main`-state record is read for it either.

If all hold, it calls `fleetforge.merge_pull` with the checked head SHA as
`head_commit_id`, so a push in between makes the forge refuse.

While `main` is red, nothing merges there, including the PR that fixes it —
that PR is the owner's merge, as every unplanned PR already is (ADR-0019 §2),
and `fleet-watch` dispatches no plan onto a red `main` either (plan 0144 D3).

## The owner's page

A `src` PR refused only at check 4 (protected paths), with checks 5–10 all
holding, pages the owner once per PR head — through the same channel as an
undecidable read (`fleet-watch notify`): title `Ready for your merge`, body
`<owner/repo>#<n> (plan <id>) at <head12>: touches <name>. Every other check
holds.` followed by the PR's web URL. A later pass at the same head sends
nothing more; a new head (a push) pages again once it, too, clears checks
5–10. A failed delivery leaves no marker, so the next pass retries. The page
is the only new output here: nothing is merged, commented on, labelled or
auto-merged on his behalf. Every other refusal — including a later check
failing on a protected-path PR, and check 3 (plan diff), which is always the
implementer's to fix — never pages.

## A `tests` PR

A body with a `Tests-for: <id>` line selects this list: autonomous repository;
base `main`; exactly one `Tests-for` line (and no `Plan:` line) naming a plan
on `main` at `ready` or `done`; every changed file under `tests/lane/**` with
no rename; nothing under a `critical: true` repository group's paths (check
`t3b`, the same check as `4b`, immediately after the `tests/lane/**` check);
the author is the lane wrapper's account (the `author` role) and not a
reviewer or `mergebot`; both reviewers approved the head; the latest
`eunomia/meeting` status on the head is `success`, was created by the
`agent_merger` account, and carries a description starting `met:` (check
`t5 meeting`, plan 0228 D4 — check 7's rule, reused, amended by plan 0249
D1b: no status, a non-`success` latest, one from another account, or a
`success` with no `met:` description — `fleet-deps` also posts `success`
there for a PR that is not a lane at all, and a status outlives a body edit
at the same head — all refuse, and none page); CI green as in check 8;
mergeable; `main` state as in check 11. Same `head_commit_id` merge.

## What it never touches

Plan, ADR, docs and deploy PRs; unplanned PRs; any PR that adds or edits a
plan beyond its own `ready`→`done` flip; anything under `docs/adr/**` or
`tests/lane/**` in a `src` PR; the enforcing files; a PR touching a critical
path group (ADR-0031 §6); every PR on a critical repository. It never rebases
or pushes, never retries a failed merge in the same pass, never schedules an
auto-merge (`merge_when_checks_succeed`), and never calls a model.

## What it reports

Every merge and every refusal past check 1 is one line on stdout (the unit's
log): the PR, the head SHA and the deciding check. A PR that stays blocked on
the same check at the same head is logged once — except check 11, where the
kind of reason (red, running, unknown, moved tip, not readable) is part of
what "the same" means, so a PR first held by a moved tip and then, at the
same head, by a red `main` logs both. An undecidable read or an identity
failure pages, once per episode, through `fleet-watch notify`; so does a
`src` PR refused only at check 4 with checks 5–10 all holding (see "The
owner's page", above), once per PR head; so does a repository whose
`main`-state record is unusable (check 11), once per repository per episode,
title "fleet-merge cannot decide", body `<owner/repo>: main's test state is
not readable (<no record | unparseable record | record <N> minutes old>)`.
That page means `fleet-watch` is not recording the repository — mergebot is not
`fleet-watch`'s watchdog, so it fires only when a PR is actually held by it,
not merely because the record is unusable.

## Making a repository autonomous — an owner step

```
fleet-config set autonomy autonomous --repo <owner/repo>
```

(plan 0105). Per ADR-0019 §2 the owner also adds `mergebot` to the repository's
merge whitelist, requires at least two approvals and requires `eunomia/deps`
(after `fleet-deps` has posted it on every open PR, `docs/deps-status.md`).
Making it critical again removes `mergebot` from the whitelist.

eunomia, talos and hosttools hold the code that enforces this ADR. They
should stay `critical` unless the owner decides otherwise.

## Check 4b's alarm, proven

Removing the `4b` call from `decide_src` and re-running
`tests/test_fleet_merge_critical_paths.py::test_critical_path_hit_refuses_and_names_the_file`
against that scratch copy merges the PR that touches the critical path
(`fake.merges == [(7, HEAD)]`, where the check holding keeps it at `[]`): the
check is load-bearing, not a no-op. The call was restored immediately after
(plan 0201).

## Why an unreadable policy is undecidable, not permissive, and why the policy files joined `ENFORCING`

A policy or catalog that cannot be read or verified against its pin cannot be
known to leave any path non-critical — "no rows say this is critical" and
"the rows are unreadable" are different facts, and a merge gate that treats
the second as the first fails open on exactly the day the policy would have
refused. `critical_globs` reads through `fleet-models.load_policy`, which for
a v2 policy also loads and hash-checks the vendored catalog (ADR-0031 §3); a
`PolicyRefused` from either becomes `Undecidable` here, pages, and merges
nothing — the same posture every other undecidable read in this program
already takes.

`config/model-policy.json`, `config/model-catalog.json`,
`config/model-catalog.pin.json`, `bin/fleet-models` and `bin/fleet-style`
joined `ENFORCING` under ADR-0031 §7 because check 4b trusts them absolutely:
a PR that loosens the policy, swaps in a different catalog, repoints the pin,
edits the reader that judges all three for the globs, or edits the matcher
those globs are judged with, can make check 4b stop seeing a path that is in
fact critical, exactly as a change to `bin/fleet-merge` itself could. Check 4
(not 4b) is what catches a PR like that, the same way it already catches a
change to `bin/fleet-merge`.

**Follow-up:** lynceus (the planned reviewing tool) should show a PR held at
check 4b the same way it is expected to show one held at check 4 — the
owner's merge, named and explained, not a silent stall.

## Known gap

Plan 0102 ran a lane only after a *human* approved the lane PR. Fleet-meet now
also accepts the two reviewers' no-tool approvals on an autonomous repository
(its `reader: reviewers` path, plan 0138); the owner should confirm that on a
real lane before relying on check 9 to pass without them.

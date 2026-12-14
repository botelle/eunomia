### bin/fleet-triage

declared

**Purpose.** Triages every test that did not pass in a meeting's findings
document, by a runner that can read the implementation, and posts the result once
per outcome as a comment on the implementation pull request. Invoked as
`fleet-triage <owner/repo> <plan-id> --impl-sha <sha> [--dry-run] [--no-post]`. It
refuses unless the findings validate and match the plan and sha, the plan on
`main` (never at `--impl-sha`, which is implementer-authored) says
`zone: public`, the repository resolves a `mediator` at ordinal 1, and that
runner is `sub-opus` (the one runner in its adapter table). The triager holds
`Read`, `Grep` and `Glob`, confined to its working directories by `--restricted`
(measured on the installed CLI, not assumed), over an exported copy of the
implementation and no other tool. The triager signs in with the operator's
Claude token, fetched for the one spawn by running the helper
`FLEET_CLAUDE_TOKEN_CMD` names (the same helper and default the orchestrator
uses for an implementer) and passed in the child's environment only, as
`CLAUDE_CODE_OAUTH_TOKEN`: never argv, never a file, never a log line. The login stored under `HOME` is not used and is never a fallback.
Every citation it returns is checked against
the files, and the wrapper, not the triager, decides what counts as verified. It
never posts a commit status or a review and never starts a fix round. After the
comment is decided (or, when every test passed or none ran, in its place), it
also acts on every lane PR this findings document names a non-pass test for,
or that never ran at all (plan 0176): closed when every one of its non-pass
tests verified `test-harness-gap`, kept open with one shared issue when a
defect verified, kept open with a contract-needed comment, or kept open and
paged once (a lane that never ran gets this last one, with no test of its own
to show). A lane whose own tests all passed gets no disposition at all —
`docs/meeting-triage.md`, "What happens to the lane".

When the triager's own output does not parse, or does not validate against
`config/meeting-triage.schema.json`, it is spawned once more in the same run,
with the identical prompt and directory (plan 0229 D3) — never for a timeout
or a usage-limit/exit-error, which a second identical spawn would not fix.
`triage.json` records `attempts` (1 or 2); only a second parse-or-schema
failure still takes the exit-3 path. On that path, and for any lane whose
disposition is `undetermined` for any other reason, a lane's own line is
also upserted onto a SEPARATE issue, `Lane-undetermined-for: <plan>`, one
line per `(lane, findings digest)` — never the `Lane-defects-for:` issue
below, whose body is rebuilt from scratch each run and would misread "could
not be triaged" as "was a defect".

**Exit codes.**
- `0`: the comment was posted, was already posted for this findings digest, every
  test passed or no test ran for this meeting (nothing to triage either way), or
  a dry run or `--no-post` completed.
- `1`: refused — findings missing, invalid or for another plan or sha, a zone that
  is not `public`, an `origin/main` tag or branch in the store, no `mediator`, a runner outside the adapter table, a token
  helper that did not run or printed no token (the reason names the variable
  and the helper's path, never what it printed), a thread that could not be
  read in full, a comment that failed the assert-before-post, or a post that
  failed. Nothing was spawned by a refusal at a gate. A dry run fetches no
  token.
- `2`: a usage error, including argparse's own exit 2.
- `3`: the triager timed out, exited non-zero or returned output that was not a
  valid document; the comment listing every non-pass as not triaged was still
  posted.

**Writes.**
- Beside the findings document, `triage.json` (the findings digest, the runner,
  the model the CLI reported, the prompt hash, the triager's raw document, each
  item's verification result, the posted comment id, and every lane's
  disposition with its pending steps) and `prompt.txt`.
- One comment on the implementation pull request, opening with
  `<!-- eunomia:meeting-triage findings=<digest> status=ok -->` or
  `... status=failed -->`. At most one `status=ok` comment per findings digest;
  a `status=failed` comment does not count as done, so a by-hand rerun for the
  same digest spawns the triager again.
- Per lane PR (plan 0176): a comment (capped at the main triage comment's own
  size; one that would exceed it pages instead of being sent), opening with
  `<!-- eunomia:lane-disposition plan=<plan> digest=<findings digest>
  head=<lane head> action=<action> -->` — this is the dedup marker a retry of
  the SAME digest is found by, never the triage comment's own url (which
  changes on every hand rerun of a FAILED digest); a genuinely new digest,
  even at the same implementation or lane head, always posts its own,
  accurate comment rather than recovering an earlier digest's — and — only
  when every one of that lane's non-pass tests verified `test-harness-gap` —
  a PATCH closing it, carrying
  `<!-- eunomia:lane-closed plan=<plan> head=<lane head sha> -->` (proof a
  close was attempted, never that it completed), followed, once that PATCH
  actually returns success, by a SECOND comment carrying
  `<!-- eunomia:lane-closed-confirmed plan=<plan> head=<lane head sha> -->`.
  Before every close attempt, a later run checks the lane's own thread for
  that confirmed marker at this exact lane head, from ANY digest — found, a
  close for this head genuinely completed before and the PR is open now only
  because a person reopened it, so the rule leaves it alone until the head
  moves. This is read straight off the forge, never from local history: an
  earlier design inferred the same fact from whichever implementation head's
  `triage.json` on disk still recorded a confirmed close, which broke once
  that one record was overwritten by a later digest's own write at the same
  implementation head. The gate re-reading a lane before acting also treats
  one further shape as a completed close rather than a terminal skip: the
  close step still pending, the comment step already done, and the PR found
  closed (not merged) at exactly this lane head — D2a's measured lie, where
  the close PATCH landed despite its own write reporting failure; the confirm
  step still runs in that case, never abandoned. A lane found closed before
  this program ever attempted its own comment keeps the ordinary "already
  closed" skip. `fleetforge` gains no verb for any of this: both
  comments and the close PATCH, and the one issue per `(repo, plan)` a
  verified `implementation-defect` or `spec-or-contract-defect` gets filed
  under (`Lane-defects-for: <plan>`, created or edited — its STATE never
  changed, whatever the lookup finds it in, since this rule holds no
  issue-reopen capability any more than an issue-close one — never
  duplicated), go through `fleetforge`'s transport directly, the
  `fleet-rebase` `_close_relanded` precedent. A lane the gate finds closed or
  moved is skipped, silently, forever at that head; one the gate could not
  even read is paged, like any other failed step, and retried. A write still
  failing after three tries, 2s/8s apart, pages once naming the retry
  command, worded for whether that retry replays pending steps or (a digest
  recorded with a failure) re-spawns the triager; a comment post is never
  blindly retried (it is not idempotent) — each attempt first checks the
  thread for its own already-landed copy. The issue lookup behind all of this
  is a single read per call, never retried AS A READ within the run (its own
  failure pages immediately instead); the one exception is the issue CREATE
  path, whose own retries repeat this same listing first, to find a duplicate
  its earlier POST actually wrote, the identical idempotency pattern comment
  posts use.
- One comment on the shared `Lane-defects-for: <plan>` issue, only while it is
  open, when this run keeps no lane for a defect and every lane GENUINELY
  passed — the strongest form of "no lane kept for a defect"
  (`docs/meeting-triage.md`, "A defect"). This fires even on the "nothing to
  triage" exit `0` path, which otherwise posts no comment on the
  implementation pull request at all; it never fires when the triager itself
  failed (exit `3`), nor when no lane ran at all (one refused, timed out or
  failed to collect — the same empty-tests shape as "every test passed", but
  `findings["all_passed"]` is false), because nothing was classified in
  either case, and it posts nothing when the issue the lookup finds is
  closed. The issue this looks up is re-checked "still open" immediately
  before every post, never cached from an earlier attempt; more than one
  marked issue is logged and resolved to the lowest-numbered,
  deterministically; its body carries the same size cap the main triage
  comment does. The lookup's own listing is capped at 20 pages; hitting the
  cap pages and retries like any other unreadable prerequisite, never reads
  as "no issue".
- A run log under the fleet work area. No database table and no event — plan
  0176 left `lane-closed`/`lane-kept` event-type registration (`bin/fleet-emit`,
  `bin/fleet-events`) as a follow-up, because the event set needs a SPEC PR.
- One issue per `(repo, plan)`, marked `Lane-undetermined-for: <plan>`, for
  any lane an exit-3 run or an ordinary `undetermined` disposition leaves
  undecided (plan 0229 D3) — created or edited, upserting one line per
  `(lane, findings digest)`, never rebuilt; its own body and marker, never
  shared with `Lane-defects-for:` above. This write is its own disposition
  step, gated on `d["pending"]` like every other, and retried on every run
  for as long as it keeps failing — never abandoned once the one-time
  "lane(s) undetermined" page for this digest has already fired, since
  that page and this write are tracked separately.

**Shape.** The comment lists the plan, the implementation sha, each lane pull
request with its head and prompt hash, and the triager's runner and reported
model, then a table of classifications whose evidence verified, the verified gap
contradictions, the items whose evidence did not verify, and the tests not
triaged. Classes are `implementation-defect`, `spec-or-contract-defect`,
`test-harness-gap`, `skip-needs-contract` and `undetermined`. A verified citation
proves the cited text exists, not that the class is right.

**Plan 0278 (prompt).** The prompt names the declared-behaviour document the
implementation worktree has: `docs/declared-behaviour/` when that directory
exists, `docs/declared-behaviour.md` when only the file does, and says there is
none otherwise.

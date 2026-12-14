# An Auto seat (plan 0237)

A seat (`fleet-models set <repo> <position> [<ordinal>] <value>`) may be set
to `auto-complex`, `auto-general`, `auto-focused` or `auto-light` — one of
the owner's four catalog tiers (`fleet-models tiers`) — optionally naming a
preferred member after a colon: `auto-complex:sub-fable`.

**`set` accepts it at `implementer`, `plan_reviewer`, `code_reviewer`,
`style_reviewer` and `lane_reviewer`** (plan 0264 wired all five and emptied
`_AUTO_LAUNCHER_PENDING`):

- `implementer`: launched by `bin/orchestrator` (`resolved_implementer_env`
  before the first phase, `resolve_phase_runner` before each later one in
  the same lease), dispatched only once `bin/fleet-watch`'s own pre-dispatch
  check resolves it.
- `plan_reviewer`, `code_reviewer`, `style_reviewer`, `lane_reviewer`:
  launched through `fleet-models reviewers … --launch`, which talos's
  dispatcher calls (operator/talos plan 0058); a held round is retried by
  `bin/mopsus`'s `review_retry_sweep`, and `bin/fleet-plan-review`'s own
  dispatch-attempt gate leaves an `auto-hold` stop to that retry rather than
  failing the job.

A reviewer position additionally refuses it until the deployed dispatcher
contract (`~/agent/contracts/eunomia-calls.json`, or
`$FLEET_REVIEW_CONTRACT`) carries a `fleet-models reviewers ... --launch`
call. Without one, talos fails a held review with `FATAL` (operator/talos
plan 0058). `tester`, `mediator`, `followup_triage`, `impl_supervisor` and
`test_supervisor` are refused until a later plan: their launch sites
(`bin/fleet-lane`, `bin/fleet-triage`, `bin/fleet-followups`, and —
for the last two — no launch site at all) are outside this plan's and plan
0237's `paths`, so their seats could not hold, page or retry.

`set` also refuses a value whose tier has no member this seat can start
(plan 0247's `SEAT_TYPE`) and the policy allows (`check_policy`), and a
named preferred member that is not itself such a member.

## Resolution

At each launch, `fleet-models.resolve_auto(con, repo, position, ordinal,
tier, preferred=..., launch=...)` resolves the seat:

1. **Members**: the tier's `RUNNERS`, minus any the seat's type cannot
   start, minus any the policy denies at this seat.
2. **Qualifying**: those for which `fleet-quota qualify` currently answers
   true.
3. **Order**: the preferred member first, if it qualifies; then every
   subscription member before any member billed per token (`billing:
   per-use`, because the owner made GLM 5.3 Complex's last resort); within
   those, the soonest known `next_reset` first, an unknown reset after the
   known ones, and runner name last.
4. **Pick the first.** The concrete runner and model are what every
   downstream reader sees — never the raw `auto-…` value.

`resolve_auto` is called two ways:

- **A read** (`launch=False` — `fleet-models reviewers <repo> <position>
  --json`, `get --resolve`): resolves and returns, but never writes, pages
  or treats a hold as a failure. A slot that would hold reports `"runner":
  null`, `"model": null`, and a `"held"` object (`tier`, `reasons`,
  `next_check`).
- **A launch** (`launch=True` — `fleet-models reviewers <repo> <position>
  --json --launch`): additionally persists or clears the `auto_hold` row,
  pages once per hold episode, and (via the CLI) exits `75` when anything
  holds.

`fleet-quota`'s review-path probe never runs a `--launch` call, whatever its
contract rule — it would write, page and close the review path every cycle
it ran a held seat (see the `_NEVER_RUN_FLAG` comment in `bin/fleet-quota`
and `tests/test_review_path_gate.py`). Its `ok` line lists such a call under
`(not run, --launch: …)`, apart from calls skipped for having no rule.

## Holding and resuming

When no member qualifies, one row is written to `auto_hold` in `fleet.db`
(`repo, position, ordinal, tier, opened_at, reason, backoff_n, next_check`),
and the owner is paged once for that hold episode — not again until it
clears. `next_check` is the earliest of the members' still-future resets and
a bounded backoff (15 minutes, doubling to 2 hours). Resumption happens only
on a fresh resolution that finds a qualifying member; a reset time or a
timer never resumes anything by itself.

Changing or disabling the seat (at the repo, or at `default` for a repo that
inherits it) deletes its row, and a hold under another tier replaces the row.
Either way the next hold is a new episode with its own page. A page that fails
is logged to stderr and never changes the exit code.

An `auto_hold` table that already exists but does not match this schema
exactly is never written. A seat with a qualifying member still resolves. A
seat that would hold reports the reason `auto_hold schema mismatch:
<difference>` and pages once; explicit seats are unaffected. "Once" is
recorded in `<fleet.db>.auto_hold_mismatch`, a marker file holding the
mismatch text (the mismatched table cannot hold it): a different mismatch
pages again, and the marker is removed once the table matches. A launch
that resolves never writes to, or deletes from, a mismatched table.

### Who holds, and who retries (plan 0264 D3)

- **`bin/fleet-watch`**, before it ever spawns the implementer: a read every
  cycle; if it resolves, the dispatch goes on and the orchestrator's own
  launch records it. If it holds, `fleet-watch` escalates to one launch call
  — writing the row and sending the page — only when the seat has no
  `auto_hold` row of that tier yet, or that row's `next_check` has passed; a
  held cycle in between logs `plan-blocked` (reason `auto-hold`) but never
  pages a second time. Dispatch stays blocked until a later cycle's read
  resolves.
- **`bin/orchestrator`**, once it is running: each phase's launch (the
  dispatch's first, and every later one in the same lease — a fix round, a
  follow-up, a merge-main retry, an owner instruction) calls `resolve_auto`
  with `launch=True` directly. A hold reached here (the race the
  `fleet-watch` check above closes, not the common case) blocks and polls at
  the steward's own cadence, holding the lease, until a fresh reading
  qualifies — never a timer.
- **A reviewer seat's held round** is talos's own `review_attempt` row with
  outcome `auto-hold` (operator/talos plan 0058). `bin/fleet-plan-review`
  treats it exactly like `quota` or `no-verdict`: the job stays `held`,
  never `failed` at `MAX_DISPATCH_ATTEMPTS`, and no second dispatch is
  spent. `bin/mopsus`'s `review_retry_sweep` is the only retry: it reads the
  seat fresh (`fleet-models reviewers <repo> <position> --json`, never
  `--launch`) and passes the row over, uncounted, while that read still
  shows `"held"`; once it does not, the row is retried once, with no probe
  (the row's `model` column holds the stored `auto-…` value, not a model).
  `mopsus review-probe` (Lynceus's on-demand probe) never sees an
  `auto-hold` row at all — it is not in that command's default outcomes.

## Reading an `auto-resolved` event

A launch that resolves appends one `auto-resolved` ledger event (plan 0264
D6; see `SPEC.md`) and logs the same facts to stderr:

```
auto-resolved repo=<repo> position=<position> ordinal=<ordinal> tier=<tier> \
  runner=<runner> model=<model> next_reset=<ts|None> skipped=<runner:reason,...>
```

The event's `detail` carries `position`, `ordinal`, `tier`, `preferred`,
`runner`, `model`, `next_reset` and `skipped` — never a credential. A read
(`launch=False`) emits nothing. A failed ledger append is logged to stderr
and never stops the launch: the hold row is still cleared and the resolved
runner is still returned.

## A policy change

`policy preview` and `policy reseat` judge an Auto seat by its tier's members.
While one member can still start and is allowed, the seat is unchanged and
listed nowhere. When none is left, both report it `blocked` with each member's
reason, and the stored value stays. Neither replaces it with a concrete runner.

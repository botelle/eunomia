### bin/mopsus

declared

**Purpose.** Triage for a plan dispatch that failed: sweeps newly failed
leases, classifies each failure, and — mode permitting — issues a short
"handle" that, when given back to this program, opens an interactive
session pre-loaded with a brief describing the failure and candidate next
actions. Reads a per-repository mode from a config file (`escalate`,
`mechanical`, `triage`, or `off`); only `escalate` is built today.

**Plan 0275.** `try_requeue` refuses to release a lease whose branch is on origin with no marked PR (or whose branch read failed), with a `requeue_skip` naming the held-lease routes (a implbot-authored PR and `respawn`, or delete the branch and `fleet-requeue`). On the gate-open path a `credential` failure is requeued only when its reason names `before any work`; the gate closes on either phase.

**Exit codes.**
- `0`: a sweep with no unbuilt-mode refusals; `mopsus list` with or
  without recorded handles; `--format json` printed successfully for a
  known handle.
- `1`, grouped: a handle given on the command line resolves to no held
  brief (never issued, or since rotated away); `--format json` given a
  handle that resolves to no known failure.
- `2`, grouped: the mode-config file is unparseable, or names a mode
  outside the closed set for any repository or the default; a plain sweep
  (no handle given) found a newly failed lease under a mode that is named
  but not built — refused, though every `escalate`-mode failure in the
  same sweep is still paged before the refusal; argparse's own exit 2 on
  a bad invocation.
- Opening a handle with a brief replaces the mopsus process with a
  configured interactive program, handing it the brief text — the
  real-world exit code from that point on is whatever that program
  produces, not one mopsus itself chooses.

**Writes.**
- Every sweep kicks off `fleet-families refresh` (plan 0261) DETACHED, under
  its own lock file (`locks/families-refresh.lock`) through the same
  `_try_start_locked` the review probe and retry use — at most one refresh
  runs fleet-wide at a time, and the sweep never waits for it (plan 0262 D3).
  The detached child is the one that writes `claude_family`/
  `claude_family_change` (`fleet-families`' own tables, documented there); a
  non-zero exit, a missing `claude`, or any other failure is appended by that
  child to `<fleet-dir>/mopsus/families-refresh.log` and never reaches this
  program's own exit code. The child never inherits `PATH`: unset,
  `FLEET_FAMILIES_CLAUDE_PATH` leaves it with none at all (so neither a
  test's `claude` stand-in nor a real one happens to answer); set, it is
  the child's whole `PATH`.
- A lease-to-handle map plus a handle counter, rewritten atomically under
  a lock.
- One file per issued handle, holding its brief text, written once and
  never overwritten.
- Stuck-plan pages (plan 0211 D4/D5): each `built`/`rejected` plan
  `blocked.json` lists is paged once, recorded in its own `stuck_paged`
  namespace of the state file, with a handle whose brief names the plan, its
  pull request and a three-action shortlist. A missing, unreadable or stale
  `blocked.json` pages nothing and is logged; the first run only records.
- Pages (one per newly failed lease, or a single summary page on a fleet
  area's first-ever sweep) through the same shared notification and
  page-log mechanism `bin/orchestrator` provides.
- Reads (never writes) the fleet's shared database, issuing only reads.
- Never touches the forge — the only forge-shaped output is two read-only
  links (a generic deep link and the direct pull-request link) shown to a
  human inside a brief when a failed lease left one.
- No event emitted; no database table written — a pure reader of tables
  `bin/fleet-collect` fills. *(Dated: this bullet describes `escalate` mode as
  first built. It predates the requeue and review-retry paths and does not
  describe them.)*
- In `mechanical` mode, for an interrupted dispatch that has an open marked
  pull request (ADR-0033, 2026-11-13): one `review-requeued` event with
  reason `interrupted`, then one `resume_request` row naming the failed lease,
  at most twice per repository, pull request and head and six times per pull
  request. For a usage limit that arrived after work began it first closes
  the stopped account's quota gate, as it does for a `quota` stop. It releases
  no lease on this path and reads the pull request from the forge.
  A review held behind a closed gate takes this path when the gate reopens,
  or when the orchestrator's hold check no longer holds the position the stop
  names because that seat was moved to another account (2026-11-17).
- `review_retry_sweep` also owns an Auto reviewer seat's own hold (plan 0264
  D3): a `review_attempt` row outcome `auto-hold` (talos's own record of a
  held `--launch` call) joins the held queue only here, never in `mopsus
  review-probe`'s default outcomes. The gate is a fresh read of the seat
  (`fleet-models reviewers <repo> <position> --json`, never `--launch`),
  not the row's own outcome: while that read still shows the slot held, the
  row is passed over — no retry, no `review-requeued` event, no spend
  against `review_retry_limit`. Once the read shows it resolved, the row is
  retried once, with no probe (its `model` column holds the stored
  `auto-…` value, not a model) — that retry does spend the limit, as any
  retry does.

- A full review pool is a hold (plan 0259, plan 0320). A resume of a stopped
  review (`_resume_review_path`) or of an interrupted dispatch
  (`_resume_interrupted`) takes one slot in the pool of every account its seats
  may spend (`bin/reviewslots.py`), all or none, and holds its slots only while it
  writes the request. When one of those pools is full, it writes nothing,
  counts nothing against any retry limit, pages nobody, and tries again on the
  next sweep. On the interrupted path the wait does not count toward the
  60-minute bound: the entry's `resume_since` or `since` stamp restarts, so
  the bound counts only the time since a pool was last found full. Every
  other `PENDING` reason keeps the bound, and a moved head, a lease that is not
  orphaned and a spent retry limit still page.
- mopsus says when it is waiting for a pool (plan 0259 D3, per pool since plan
  0320). If a sweep had a due gate probe, a due retry or a resume that found a
  pool it needs full, and started no child holding that pool, the sweep ends by
  writing `<fleet-dir>/locks/review-slot-wanted` (the time, what waited, and
  `pools`: every pool the missed work needs, not only the full ones, so the queue
  starts no newer job in any of them while it waits). A missed item is left out
  only when a child started this sweep already holds every pool it needs; a
  sweep with nothing waiting removes it, and only after the child already
  holds its slots. The marker is fresh while the file is under 660 s old (two 300
  s launchd `StartInterval`s plus 60 s), so a mopsus that has stopped running
  stops holding the queue back; one with no `pools` key names every pool. It is
  advice for the review queue, never a lock; mopsus never waits on a slot. The
  drain and families-refresh locks never write it.
- A review retry has one child at a time per review (repo, PR, head): the
  child holds a per-review lock under `locks/review-retry-rows/` beside its slots, so
  with more than one slot in a pool a second sweep or a review-probe starts no
  duplicate that would reset and dispatch the same head twice. That is not a pool
  wait and writes no marker.
- Review retries and probes run in a detached child that holds slots in the
  review pools (plan 0320, ADR-0038; they replaced `review-retry.lock`, which
  nothing takes now). A retry takes one slot in the pool of every account its
  row's seats may spend (every active ordinal of the position), a gate probe one
  slot in the pool of its own account (`session`, `weekly` and `model:<bucket>`
  are the `claude` pool; a `vendor:<account>` gate is still never probed). The
  slots are taken before the child starts, all or none and without waiting, are
  passed to it as a comma-separated list of fds, and the child holds its whole set
  for its probe and its retry and releases every one on exit. No gate check stands
  in front of a probe. The drain (`review-drain.lock`, up to
  `review_drain_concurrency` retries) is outside the pools and takes no slot.
- A seat's account is found by its order (plan 0259 D4):
  `account_for_ordinal(repo, position, ordinal)` places the ordinal in
  `fleet-models`' sorted active ordinals and takes `reviewer` for the first
  place and `second_reviewer` for the second, so a re-added second reviewer
  (ordinal 3) is still the second. A row with no position, or an ordinal not
  in the list, keeps the old mapping (ordinal 2 is the second). A list that
  cannot be read leaves the row undecided for that sweep.
- A draft that is a test lane is live (plan 0259 D5): a head branch
  `agent/tests/<plan>/<runner>` with `fleet-meet`'s `lane_problem` clean. A
  stopped review on one is retried; any other draft is still left out.

**Shape.** A brief: fixed fields (repository, plan id, lease, branch,
failure reason, process exit code, whether it timed out, elapsed time,
pull request if any, run-log and transcript paths), the tail of the run
log, and — once classified — a numbered list of candidate actions with
their cost. `mopsus list` stdout: one line per handle.

`UNDECIDED:` `mopsus list` is special-cased ahead of argument parsing, so
trailing tokens after `list` are silently ignored rather than rejected,
unlike every other subcommand.


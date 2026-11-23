### bin/fleet-deps

declared

**Purpose.** Keeps up to three commit statuses on the head of every open pull
request targeting `main` in each repository the watcher scans. `eunomia/deps`:
`failure` when the pull request names a plan (`Plan: <id>`) that is not on
`main` at `ready` or `done`, or whose dependencies are unmet; `success` for
everything else, including a pull request naming no plan; `pending` when it
cannot decide. `eunomia/meeting` (plan 0145): `success`/`failure` once a lane
pull request's meeting against its merged implementation has a result;
`success`, "not a lane pull request", for a pull request with no tests
marker; `success`, "not a lane: hand-filed tests PR, owner merge" (plan 0249
D1), for a pull request whose only marker is a changed file, every changed
file a plain change under `tests/lane/` with none elsewhere, no `Tests-for:`
line and no `Plan:` line; no status at all — absent, not `pending` or
`failure` — for a lane with no meeting result yet or a refused tests marker.
An absent `eunomia/meeting`, on any pull request, pages the owner once per
episode after it persists past `FLEET_DEPS_MEETING_ABSENT_PAGE_H` (default
6 hours; 0 disables) — except while the lane is only waiting on its
implementation pull request to open or finish review, which is never a fault
and never starts that clock (plan 0249 D2). `eunomia/plan-lint` (plan 0177):
`failure` when `bin/fleet-plan`'s own `lint()`, run read-only against that
repository's `plans/` directory and `governance.yaml` at the pull request's
head, finds a problem in a plan file the pull request adds or modifies;
`success` at 0 problems; `pending` when the files cannot be read; no status
at all when the pull request changes no file under `plans/`. Subcommand:
`once` (one pass).

**Exit codes.**
- `0`: a pass completed, including one where some pull requests were
  undecidable (those post `pending` and page) or the repository list could
  not be read (paged, nothing checked).
- `2`: a refused run (no token from the configured helper, or the token's
  account is not the agent merger; nothing is posted and it pages), or a
  missing or unknown subcommand.

**Writes.**
- A commit status in the context `eunomia/deps`, one in `eunomia/meeting` for
  a pull request that carries a tests marker, and one in `eunomia/plan-lint`
  when the pull request touches `plans/`, on each pull request head — each
  posted only when its state or description differs from the latest status
  in that context created by the agent merger account itself; another
  account's status in the same context never suppresses a post.
- A push notification once per episode for a refusal, an unreadable list, a
  `pending` pull request (`eunomia/deps` or `eunomia/plan-lint`), or a pull
  request whose `eunomia/meeting` has stayed absent past the threshold for a
  reason that is not a wait on its implementation pull request (plan 0249
  D2), through the same channel as the other watchers, and marker files
  recording which episodes have been paged.
- Never uses any other account's token and never falls back to one. Reads
  the watcher's dependency check and `fleet-plan`'s lint without modifying
  either. Nothing is executed from a pull request's checkout: only its
  `plans/*.md` and `governance.yaml`, read through the forge into a
  temporary directory removed at the end of each check, are ever passed to
  `lint()`.
- Stdout: nothing. Stderr: one line per status posted or refusal.


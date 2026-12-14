### bin/fleet-credits

declared

**Purpose.** The one writer of the API-credits ledger (plan 0146, ADR-0023). The
owner opens a window of at most seven days (`on --days N`), closes it at once
(`off`), and frees an expired reservation by hand (`release ID`); `on` and
`release` refuse unless stdin is a terminal. `status [--json]` prints the open
window, the month's spend against its cap, and per-pull-request spend, each
alongside how much of it is marked estimated. `decide`
answers `subscription`, `credits` or `hold` for one review and, on `credits`,
reserves the budget it hands out; `decide --peek` answers the same and reserves
and emits nothing. `record` stores the spend the reviewer reported and settles
the newest open reservation, once per session: a repeated session inserts,
settles and emits nothing, prints the row with `"duplicate": true`, says on
stderr which fields differ, and exits 0 (plan 0270); `record --dry-run` prints the row and writes
nothing. `record`/`record-job --estimated` (plan 0263) marks the stored
dollar figure as priced at an unpriced Claude version's predecessor rate
rather than its own — a cap counts it exactly as any other dollar. `refused`
records a refusal, at most once per repository, pull request
and reason per window. A reservation nothing settled within four hours is
booked at its full amount. The program never reads or holds the API key.

**Exit codes.**
- `0`: any answer the program could make, including `off` with no window open.
- `1`: `on` or `release` without a terminal or refused by a check; `decide`
  could not read the database or the gate (callers treat that as `hold`).
- `2`: argparse's exit on malformed arguments, such as `--days` outside 1 to 7
  or a bad `--usd`.

**Owner commands and paging at a terminal.** `on`, `release`, `grant` and
`revoke` run at a terminal, where `bin/orchestrator.notify()`'s five channel
variables are never set (a launchd plist sets them, not a shell).
`_require_owner`, once it has confirmed stdin is a terminal, calls
`bin/ownerchannel.py`'s `adopt()` to copy those variables out of the
installed watcher's plist before the command's own page, so one of these run
by hand still reaches the owner's phone (plan 0265).

**Writes.**
- `fleet.db`: the tables `credit_window`, `credit_reservation`, `credit_spend`,
  `credit_notice` and `credit_release`, created on first use, every row stamped
  with `created_at` and `updated_at`. `credit_spend` and `credit_job_spend` carry
  an `estimated` column (plan 0263), migrated into an older database on open.
- Events: `credits-window-opened`, `credits-window-closed`, `credits-spent`,
  `credits-cap-reached`, `credits-reservation-expired`, `credits-refused`,
  `credits-grant-given`, `credits-grant-revoked` and `credits-job-spent`,
  each with the detail keys SPEC.md names. Pages for a window opening or
  closing, a cap reached and an expired reservation, each once per window.
- Stdout: `decide` prints one JSON object with `bill`, `budget_usd`, `reason`
  and `window_ends`; `record` prints the row; `status` prints text or JSON.
- No forge object, and no network call except the dispatcher probe `on` runs.


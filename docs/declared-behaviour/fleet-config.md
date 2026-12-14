### bin/fleet-config

declared

**Purpose.** The single writer for a small, closed set of fleet-scoped
settings (the dispatch concurrency cap, and the per-runner test-lane run
cap `lane_run_cap`, which has no default) held in the fleet's
shared database, with every change also appended as a durable event so the
setting can be rebuilt from the event ledger alone if the database is
lost. Subcommands: `get`, `set`, `list`.

`review_slots` (plan 0320, ADR-0038) is how many reviews may run at once in
each vendor account's pool, queue and mopsus together. Its value is a
comma-separated `<pool>=<n>` string over the pools `claude`, `codex`, `gemini`
and `muse` (`n` an integer 1 to 12; no bool, float, sign or repeat; an unknown
pool such as `openai` is refused by name, and `0` is refused because pausing an
account is its gate's job), printed canonically with every pool in that order:
a pool not given is 3, so the default is `claude=3,codex=3,gemini=3,muse=3`.
`set review_slots codex=5` lays the pools it names over the stored value, so it
changes codex alone and leaves the others as they were; the read-and-write
happens in one write transaction, so two concurrent sets of different pools both
survive. It has no environment variable: a tunable is a setting changed in
Lynceus (plan 0067), or with `fleet-config set` until that ships.

`credits_intakebot_job_usd` and `credits_intakebot_monthly_usd` have a built-in value
and no environment variable (plan 0270): only `fleet-config set` changes them,
so the intakebot worker's own environment cannot raise its caps.

A second, closed set of settings is repo-scoped (`review_bar`, `autonomy`,
`intakebot_filing`, `main_tests_contexts`): `get`, `set` and `unset` each take
`--repo <owner/repo|default>`, resolved as the repository's own row, else
the `default` layer's row, else a built-in. `--repo default` is accepted
for `review_bar`; for `autonomy` and `intakebot_filing` it accepts only their
one built-in value; for `main_tests_contexts` it is refused outright —
`main_tests_context_prefix` (a fleet-scoped key) is the one fleet-wide
fallback, so a `default` row for `main_tests_contexts` would compete with
it silently. `main_tests_contexts` has no built-in value either: `get` on a
repository with no row of its own prints `unset` (JSON `"value": null`)
and exits 0, the same as a fleet-scoped key with neither an environment
fallback nor a default.

A third, closed set is subscription-scoped (plan 0236): `auto_use_limit_percent`,
`expected_windows`, `model_use_limit_percent`, `reset_schedule`. `get`, `set`
and `unset` each take `--subscription <claude|codex|gemini|muse>`; any other
label is refused. Every subscription key has a builtin default (`get` with
no row prints it, source `builtin`), so `unset` always has somewhere to fall
back to — unlike the repo-scoped `default` layer, there is no shared
fallback ROW here to compete with. Storage, the `fleet-setting-changed`
event (with `subscription` in its detail) and the ledger rebuild follow the
exact same shape as the repo-scoped keys. See `docs/auto-quota.md` for what
each key means and its full validation.

**Exit codes.**
- `0`: success for `get`, `list`, and `set` (including a no-op `set` to an
  already-current value).
- `1`: `get` given a key outside the closed settings set, or a repo-scoped or
  subscription-scoped key whose table could not be read; `set` given an
  unknown key, an unknown subscription label, a value that fails that key's
  own validation (for `model_use_limit_percent`, including a bucket that is
  not that subscription's own), a `--repo default` the key refuses, or the
  durability write to the event ledger failing — in which case the whole
  database write is rolled back, so a change is never made unless the
  ledger accepted it too.
- argparse's own exit 2 on malformed CLI arguments.

**Writes.**
- Database: a settings table (one row per key: current value, last-changed
  timestamp) and an append-only change-audit table (one row per write: an
  id, timestamp, an actor string, a source label, the key, and its old and
  new value); the repo-scoped and subscription-scoped keys each get their
  own pair of tables in the same shape, keyed by repo or subscription label
  instead of a single row per key.
- Event emitted on every value-changing `set`: `fleet-setting-changed`,
  appended before the database transaction commits. `detail` carries
  exactly the key and its old and new value — a repo-scoped change adds
  `repo`, a subscription-scoped change adds `subscription`, a host-scoped
  change (plan 0286: `host_setting` and `host_setting_change`, written by
  `set_host_value`/`unset_host_value` and called only by `fleet-hosts`;
  there is no host verb on this CLI) adds `host`; documented as
  never to carry a credential.
- Stdout: `get` prints the key, its value, source, and last-changed time
  (or the same as JSON). A key with neither an environment fallback nor a
  default (`lane_run_cap`) with no row prints `unset`, source `unset`
  (JSON `"value": null`) and exits 0; `list` prints one line per row; `set` prints a
  confirmation or "unchanged" line.
- No forge object; no filesystem writes beyond the database file and its
  own journal sidecars.


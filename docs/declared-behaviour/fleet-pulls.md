### bin/fleet-pulls

declared

**Purpose.** Read-only CLI over an index of pull requests a separate
collector has already ingested into the fleet's shared database (`status`,
`show` subcommands). This file also defines the ingest routine the
collector calls into, but exposes no `ingest` subcommand of its own.

**Exit codes.**
- `0`: the subcommand produced its normal report.
- `1`: `show` given a repository/number pair with no matching row.
- `2`: the database is unusable — no database file at the configured path,
  or the database predates the pull-request tables.
- argparse's own exit 2 on malformed CLI arguments.
- The internal collection routine does not itself call an exit; it returns
  a report and never raises for an environmental failure (missing token,
  unreachable forge, a page that is not a list, an unreadable
  `config/repos.conf`, or its own per-sweep time budget running out
  mid-walk or mid-window) — those become entries in its returned report,
  not a process exit code. Exit-code behaviour for a collection run is
  owned by `bin/fleet-collect`, not this file.

**Writes.**
- The CLI subcommands open the database read-only and write nothing to
  disk; output is to stdout (data) and stderr (diagnostics).
- The internal collection routine (invoked by the collector, not directly)
  writes into the shared database: a table of one row per pull request —
  its state, when it opened/closed/merged, who opened it, a `Plan: <id>`
  marker read from its description if present, whether its description
  opens with a specific filing tool's own marker text, and, only when that
  marker and that tool's own account match, a filer's forge user id and a
  display name read from one specific hidden comment line; and a
  single-row table recording when the index was last swept, when it last
  succeeded, its last error, and how far a multi-page backfill or a
  windowed catch-up has gotten. Table and schema ownership belongs to
  `bin/fleet-collect`; this file's routine only inserts and updates rows
  within that schema.
- Subprocesses (from the collection routine only): one call to a
  configured token-helper command to obtain a forge API token (refused
  outright if the configured command name suggests elevated/admin scope) —
  the same helper and the same refusal `bin/fleet-ci` uses, shared rather
  than duplicated.
- HTTP calls: GET only, against the forge's cross-repository pull-request
  search. No forge object is ever created or modified. No event is
  emitted.
- `show` writes one row, as JSON, to stdout; every other subcommand's data
  output also goes to stdout, its diagnostics to stderr.

**Shape.** A pull request's title and full description are read by the
collection routine to derive the facts above and are never themselves
written to any column — see this file's own module docstring and
docs/fleet-db.md's "Pull requests" section for what that derivation does
and does not allow a reader to conclude about who filed something.

**Plan 0278 (windows).** An incremental window records its own start in
`pull_request_sync.window_started_at` when it begins and clears it when it
finishes; a finished window sets `complete_through` to that start, not to the
start of the sweep that happened to finish it, so a pull request updated while
the window was cut short is read by the next window. A window left pending by a
sweep before plan 0278 has no recorded start; when it finishes, `complete_through`
stays where it was, so the next window re-reads from the old watermark.

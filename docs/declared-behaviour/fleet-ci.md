### bin/fleet-ci

declared

**Purpose.** Read-only CLI over CI data a separate collector has already
ingested into the fleet's shared database (`failures`, `show`, `missing`
subcommands). This file also defines the ingest routine the collector calls
into, but exposes no `ingest` subcommand of its own.

**Exit codes.**
- `0`: the subcommand produced its normal report, including "zero failing
  tasks".
- `1`: a data-availability condition specific to the subcommand — no CI
  tasks recorded at all for the requested repository (distinguished from
  "zero failures"); `show` given a task id with no match; a matched task
  with no stored log body.
- `2`: the database is unusable — no database file at the configured path,
  the database predates the CI tables, or a database read raised.
- argparse's own exit 2 on malformed CLI arguments.
- The internal collection routine does not itself call an exit; it returns
  a report and never raises for an environmental failure (missing token,
  unreachable forge, unreachable log host) — those become entries in its
  returned report, not a process exit code. Exit-code behaviour for a
  collection run is owned by `bin/fleet-collect`, not this file.

**Writes.**
- The CLI subcommands open the database read-only and write nothing to
  disk; output is to stdout (data) and stderr (diagnostics).
- The internal collection routine (invoked by the collector, not directly)
  writes into the shared database: a table of CI task metadata, one row
  per task; a table of stored log bodies — a compressed, redacted text
  blob per task that has one, with a record of which redaction rule fired
  and how many times, never the matched text; a table recording each
  repository's last sync attempt, its last success, and its last error.
  Table and schema ownership belongs to `bin/fleet-collect`; this file's
  routine only inserts and updates rows within that schema.
- Subprocesses (from the collection routine only): one call to a
  configured token-helper command to obtain a forge API token (refused
  outright if the configured command name suggests elevated/admin scope);
  one outbound call per sweep to the host holding CI logs, either local or
  over a single non-multiplexed remote shell session running a small
  embedded script that in turn decompresses each requested log through a
  standard compression tool.
- HTTP calls: GET only, against the forge's API (repository search, and a
  CI task list per repository). No forge object is ever created or
  modified. No event is emitted.
- `show` writes the decompressed, redacted log body of one task to stdout;
  every other subcommand's data output also goes to stdout, its
  diagnostics to stderr.

**Shape.** Log bodies pass through an ordered table of redaction rules
(private keys, basic-auth URLs, bearer/authorization headers, several
vendor token shapes, JWTs, cloud access-key ids, a vault token shape, a
generic `key=value` assignment rule, and a catch-all long-hex-run rule)
before storage; each matched span is replaced by a `[redacted:<rule>]`
marker, never the original text. `failures` stdout is a summary line and a
column table; `missing` stdout is counts per log-retrieval state followed
by one line per matching task.

`UNDECIDED:` this file's own documentation states there is deliberately no
`ingest` subcommand, yet the same file defines and exports the collection
routine that is the actual write path, invoked only by `bin/fleet-collect`
— a reader of the CLI surface alone would not discover that this file is a
load-bearing writer through a non-CLI entry point.


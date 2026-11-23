### bin/fleet-collect

declared

**Purpose.** The collector: ingests local and remote sources into the
fleet's shared database — session transcripts (Claude's own, and, plan
0197, every other writer family's own raw output), the event ledger,
per-lease run logs, and (by default only against the live fleet area) CI
task data from the forge and a remote log archive, plus a fifth source,
plan 0223: an index of every pull request of every repository the fleet
tracks, kept current with one small forge request per sweep.

**Exit codes.**
- `0`: the sweep completed with zero per-file or per-source ingest
  failures, and no failure reconstructing the settings table.
- `1`, grouped (all converge on the same final code, so the cause is not
  distinguishable from the exit code alone): one or more transcript files
  failed to parse or ingest; one or more writer transcripts could not yet
  be correlated to the run log that names the runner and model that
  produced it (plan 0197 D1 — retried on the next sweep, not dropped);
  one or more event-ledger files (current or rotated) failed to ingest;
  one or more run-log files failed to ingest; the settings-table
  reconstruction step raised while replaying ledger events; the CI source
  raised outright, or reported one or more individual log-fetch failures;
  the pull-request source raised outright, or reported a failure for the
  sweep — an individual page-fetch failure, its own time budget running out
  mid-walk or mid-window, or `config/repos.conf` being unreadable; the
  target database's schema version is newer than this build understands —
  refused unconditionally before any source is scanned.
- No argparse (its only input is an optional positional database path),
  so there is no argparse exit-2 path.

**Writes.**
- The database at the given path, or a default path under the fleet's
  data area, created with parent directories if absent.
- Owns and fills tables for: session summaries, individual conversation
  turns, tool calls, per-source ingest bookkeeping (path key, size,
  modification time, ingested-at, last error), a mirrored copy of the
  event ledger, and the run-log phase stream; on the CI path, also the CI
  task/log/sync tables described under `bin/fleet-ci`; on the pull-request
  path, also the pull-request and pull-request-sync tables described under
  `bin/fleet-pulls`. Two derived views are dropped and recreated every
  run.
- Also fills the settings and settings-change-audit tables the first time
  they are absent or empty, by replaying `fleet-setting-changed` events
  just ingested.
- Reads three local sources under the fleet area it is pointed at (a
  transcript tree, the event ledger, and per-lease run logs); a fourth
  local source, the orchestrator's own writer-output tree (plan 0197 D1),
  runs under the same default-area gate as the CI source below — a
  relocated fleet area (every test's own) reads nothing there unless told
  to, so a test cannot read the real tree of the host running it; a fifth,
  network source runs by default only against the live fleet area (or
  when explicitly enabled): the forge's task list over HTTPS, and one
  remote call per sweep to fetch a compressed CI-log archive, decompressed
  locally through a standard compression tool. A sixth, also network and
  under the same default-area gate: one or a few cross-repository
  pull-request search requests per sweep, scoped to the repositories the
  fleet tracks.
- No forge object is ever created or modified — every remote call is a
  read; no event is emitted — this program only derives from the ledger,
  never adds to it.
- Stdout: an ingest summary, the database path and size, a CI summary
  when that source ran, a pull-request summary when that source ran, and
  settings-reconstruction status. Stderr: one warning line per failed
  file or source, naming the key and continuing; the first several
  individual CI task and pull-request page failures are also listed.

**Shape.** Every stored free-text field that could carry sensitive
content (a run-log fact blob, an event detail blob, a tool call's target)
is redacted before storage, and a short "target" label for a tool call is
kept deliberately narrow — a file path, a shell command's verb only
(never its arguments), or a subagent's type and description.


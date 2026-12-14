### bin/fleet-sessions

declared

**Purpose.** Which Claude Code session on this host is on which pull request, and
whether it is waiting on the owner (plan 0238). `list` is a read-only scan of
`~/.claude/projects` (and the reviewer transcript root) plus the one table
this file owns (`session_link`); `stamp` is that table's one writer; `backfill`
is a one-time, idempotent catch-up for it from past `forgejo-open-pr.sh`
output. See `docs/fleet-sessions.md` for the full field-by-field derivation.

**Exit codes.**
- `0`: `list` and `backfill` always (an environmental failure — no db, no
  token, an unreachable forge — degrades the answer, e.g. a PR's `state`
  reading `unknown` or `prs` carrying no forge-derived fields, rather than
  failing the run); `stamp` on a successful write.
- `1`: `stamp`, for anything other than a missing session id — an
  unreadable/unwritable database, a malformed `--repo`. One line on stderr,
  never a traceback. A caller must treat this as advisory, per
  `docs/fleet-sessions.md`'s "A caller must never fail its own work because a
  stamp failed".
- `2`: `stamp`, when `CLAUDE_CODE_SESSION_ID` is absent from the environment
  — the one case this file refuses outright, because nothing else it could
  do is a safe guess at identity. Argparse's own exit `2` on malformed flags
  for every subcommand.

**Writes.**
- `session_link` in `fleet.db` (schema owned here, created with `CREATE
  TABLE IF NOT EXISTS` on every `stamp`/`backfill` write — `bin/fleet-collect`
  is never touched and never asked to know of this table): one row per
  `(session_uuid, repo, pr)`, written by `stamp` (`kind` `opened`/`pushed`)
  and, with the weakest `kind` (`backfill`), by `backfill`. A repeat write
  updates `updated_at` and never lowers `kind`.
- A small JSON cache file (`--pr-cache`, default
  `~/dev/.fleet/fleet-sessions-pr-cache.json`): a 60-second echo of forge
  reads `list` has already made, holding nothing durable. Losing it costs one
  extra forge read, never a wrong fact.
- `list`'s data goes to stdout (a `wrap_up` ask in it is redacted by
  `bin/fleet-collect`'s `_redact`: the conf's `content` shapes, then its own) (one JSON array with `--json`, one line per
  session otherwise); diagnostics nowhere — an unreadable transcript or an
  unreachable forge is absorbed into the answer (`unknown`/absent fields),
  not reported on stderr, because `list` is meant to run from a live API on
  every refresh.
- `backfill`'s report (counts by scanned/matched/skipped/rows) goes to
  stdout, as JSON with `--json` or one summary line otherwise.
- HTTP calls (`list` only, resolving an open PR's reviews and combined
  status): GET only, through `fleetforge.py`, with the implbot token from
  `bin/fleet-ci`'s own token helper. No forge object is ever created,
  modified, approved, or merged.
- Subprocess calls: `git -C <path> remote get-url origin`, once per distinct
  worktree `cwd` per `list` run — reads the configured remote string only,
  dials nothing.

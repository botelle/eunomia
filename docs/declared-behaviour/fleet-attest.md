### bin/fleet-attest

declared

**Purpose.** Tests every change record against checks A1-A8 of
`docs/change-management.md` and reports each exception. Read-only: it holds
neither the recorder's key nor its token, pushes to no remote, and calls no
model. Subcommands: `check`, `report --month YYYY-MM|previous [--rerun]`.

**Exit codes.**
- `0`: the pass completed, with or without exceptions.
- `2`: a refusal or an unreadable input: no start SHA for any run with no
  prior report, a month that already has a report (without `--rerun`), or
  malformed flags.

**Writes.**
- `reports/YYYY-MM[.rN].md` and `.json` and `protection/<owner>/<repo>/<YYYYMMDDTHHMMSSZ>-<sha12>.json`
  (a new file per changed snapshot) under `FLEET_ATTEST_SPOOL`; `fleet-record publish` is their only reader.
- A page through `fleet-watch notify`, once per `check` run, only for
  exceptions not seen in an earlier run.
- Stdout/stderr: one line per repository and per exception.

**Plan 0278 (exception ids).** An exception id is
`<check>-<class>-<owner>--<repo>-<key>`. The key is the commit's sha12 for a
per-commit exception, `<old start sha12>..<new tip sha12>` for
`history-rewritten`, the ledger event's id for a ledger `control-change`, the
sha12 of the snapshot for a protection change, and `nostart` for "no start SHA",
so that lasting condition keeps one id until `--from` is supplied and pages
once. A disposition file named with the old form
(`<check>-<owner>--<repo>-<key>.md`) still disposes the one exception of the new
form that shares its check and old key; when two share them it disposes neither,
and the report names the file as ambiguous. Old files are never renamed.

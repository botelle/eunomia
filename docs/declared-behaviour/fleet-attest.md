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
- `reports/YYYY-MM[.rN].md` and `.json` and `protection/<owner>/<repo>.json`
  under `FLEET_ATTEST_SPOOL`; `fleet-record publish` is their only reader.
- A page through `fleet-watch notify`, once per `check` run, only for
  exceptions not seen in an earlier run.
- Stdout/stderr: one line per repository and per exception.


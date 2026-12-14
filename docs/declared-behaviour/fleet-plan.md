### bin/fleet-plan

declared

**Purpose.** Subcommands over feature plan files: `lint`, `list`, `show`,
`audit`, `graph`, `ledger`.

**Exit codes.**
- `0`: `list`; `show` (id found); `ledger` (repository scope resolved,
  regardless of database state); `lint` with zero errors; `audit` with no
  refusal (a finding of "not built" is itself a normal, non-failing
  result); `graph` with no dependency cycle.
- `1`, grouped: `lint` — at least one plan fails validation (missing or
  invalid required front-matter, a missing required section, an id not
  matching its filename, an id claimed twice, an unresolvable or cyclical
  dependency, or an unfilled required section); `show` — no plan resolves
  under the given id; `audit` — refused outright because the checkout is a
  shallow clone (or shallowness couldn't be confirmed) or the target
  ref's tree couldn't be read; `graph` — the dependency graph contains a
  cycle (the graph is still emitted; the exit code is the only failure
  signal).
- `2`: `ledger` — the repository couldn't be determined and none was
  given explicitly, or the given plan files resolve to two different git
  checkouts (plan 0224 D1 — no rows are printed either way); argparse's own
  exit 2 on a missing or unknown subcommand or an invalid choice value.

**Writes.**
- Nothing on disk by default — every subcommand except `graph --out` is
  read-only over the plan files, the pointed-at database (opened
  read-only for `ledger`), and, for `ledger --verdict` or
  `ledger --with-filings`, the forge.
- `graph --out PATH` writes the chosen format (a graph document, a diagram
  description, or an image) to that path; with no `--out`, the same text
  goes to stdout.
- No event, no forge object created or modified, no database table
  written — the whole program is a reader and reporter.

**Shape.** `lint` errors and dependency warnings are one string per
finding. `audit`'s per-plan result names its state (not built, touched
after filing, undecidable, error) plus supporting evidence, scoped to
draft-status plans only. `graph` emits a node/edge/cycle structure, each
edge carrying its form (a plan dependency, a path dependency, or an
external one) and whether it is satisfied. `ledger` emits per-plan rows
(status, run count, outcome, pull-request state, review rounds, a
classification of claimed/stalled) alongside a fixed set of caveat notes
explaining what that classification does and doesn't mean. Both `approved`
(plan 0224 D1) and, by default, `submitted` (D4) are read from the git
history and pull-request index of the checkout the PLAN FILES passed on
the command line are in — found with `git rev-parse --show-toplevel`, never
from this process's own directory or `REPO_ROOT`. In `--format json` only
(plan 0196), every row also carries `submitted_by` (`"intakeapp"`, `"cli"`,
or `null`), `submitted_by_user`/`submitted_by_name` (plan 0224 D4/D5, the
filer's forge id and display name when known, else `null`) and `stages`
(plan 0225) — a fixed-order object keyed `submitted`/`approved`/`test`/
`implementation`/`ci`/`review`/`merged`, each naming its own state
(`empty`/`running`/`completed`/`failed`/`unknown`), timestamps, attempt
count, budget, token usage, time spent in the stage, `failures` (a count),
`pr` (its own pull request number, or `null`) and `note` (one sentence, or
`null`); each row also carries `total_seconds`,
`tokens_total` and `waits_on` (plan 0226): `null` exactly when the plan
file's own `status` is `done` or `abandoned`; otherwise `{kind, stage,
since, detail, pr}`, `kind` one of `merge`, `running`, `question`,
`not_closed`, `draft`, `failed`, `held`. See `docs/plan-ledger.md` for the
full shape. For `not_closed` with a `partial` hold, `detail` carries a fixed
sentence naming the pull request and never any pull-request or event text
(plan 0271). The JSON
also carries a top-level `pull_index` object naming
whether `bin/fleet-pulls`' own index is `absent`, `unread`, or `ok` in this
`fleet.db`, with no forge request made to produce it. `--verdict` and
`--with-filings` additionally read the forge for each row's filing pull
request (same effect on `submitted`/`submitted_by` as each other) and,
for `--with-filings`, append rows, `status: "in-review"`, for plan files
added by an open pull request not yet on `main`.


### bin/fleet-arena

declared

**Purpose.** Runs one cell of a model comparison against a single arena
repository (`cell`), lists cells (`list`), or shows one cell's full record
(`show`). A cell is a real dispatch of the orchestrator with the
`implementer` position pinned to a chosen runner; `--base` is an assertion
checked against the arena's `origin/main`, not a selector.

**Exit codes.**
- `0`: success. `cell` prints the new cell id on stdout; `list` prints one
  line per cell (or "no arena_cell rows"); `show` prints the full record.
- `1`: refused or failed — an unknown or unwired position or runner, a
  `--base` that is not a full SHA or is not the arena's `origin/main`, an
  unreadable plan at the base, a dispatch failure (lease mint or
  orchestrator spawn), or `show` given an unknown cell id. Refusals happen
  before any row is written.
- argparse's own exit 2 on malformed CLI arguments.

**Writes.**
- The shared database: one `arena_cell` row and seven
  `arena_cell_assignment` rows per cell, written in one short transaction
  before dispatch; a dispatch failure afterward updates the row to
  `outcome='failed'` and never deletes it.
- One lease record per cell, naming the branch `cell/<plan-slug>/<cell_id>`,
  through `fleet-claim`; and the orchestrator process it spawns.
- `list` and `show` write nothing. Diagnostics go to stderr.
- No event is emitted. It never merges a branch and never changes a plan's
  status.

**Shape.** `list` lines: cell id, timestamp, repo, round, outcome, PR
number, branch. `show` prints `key: value` lines for the record followed by
one line per assignment row (position, ordinal, runner, source, effective).


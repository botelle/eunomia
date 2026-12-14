### bin/fleet-families

declared

**Purpose.** Asks the installed Claude CLI which full model version each
family name (`fable`, `opus`, `sonnet`, `haiku`) resolves to, stores the
answer, pages the owner once when it changes, and lets the owner bridge one
family to a named full version until the CLI's own answer next changes
(plan 0261, ADR-0026 §5 as amended 2026-11-30). Subcommands: `refresh`,
`status [--json]`, `model <family>`, `previous <full-id>`, `bridge <family>
<full-id>`, `unbridge <family>`. Nothing yet reads the stored answer to
route a model — plan 0262 wires that.

**Exit codes.**
- `0`: `refresh` with no family refused, including a no-op run where the
  CLI's path and `--version` match every stored row and no model process is
  started; `status`/`model`/`previous` printing their answer;
  `bridge`/`unbridge` completing (`unbridge` with no bridge set is also `0`).
- `1`: `refresh` where one or more families' CLI answer was refused (a
  pattern mismatch, a missing init event, or a timeout) — the other
  families are still probed and stored; `model`/`previous` when the
  database, the table, or the row does not exist; `status` when the
  database or either table does not exist; `bridge`/`unbridge` run with
  stdin not a terminal, `bridge` given a family outside the four, an id
  that does not match `claude-<family>-<digits>(-<digits>)*`, a family
  with no stored row yet, or an id the one-turn proof's `modelUsage` did
  not name.
- `2`: argparse's own code on a missing or unrecognised subcommand.

**Writes.**
- Database: `claude_family` (one row per family — PK `family` — holding the
  CLI's own answer (`cli_model`, `cli_version`, `cli_path`) and, when the
  owner has bridged, `bridge_model`/`bridge_cli_model`; both `NULL` when no
  bridge is set) and `claude_family_change` (append-only: `family`,
  `old_model`, `new_model`, `source` — `cli` | `bridge` | `bridge-expired`
  — `cli_version`, `paged_at` null until its one page is sent). The VERSION
  IN FORCE is `bridge_model` when set, else `cli_model`. `refresh` is the
  only writer of the CLI columns; `bridge`/`unbridge` (owner only) are the
  only writers of the bridge columns. Every insert and update goes through
  one helper (`_write_family`), which appends a change row iff the version
  in force moved, and never on a family's first-ever fill.
- One page per unpaged `claude_family_change` row, through
  `bin/orchestrator`'s `notify`, naming the family, the old and new version,
  the old and new CLI version, and (a few words each) whether
  `config/model-catalog.json` and `config/model-prices.json` already carry
  the new version — then stamps `paged_at` so a crash between the write and
  the page, or a repeated `refresh` of unchanged state, never sends it
  twice. A family's first-ever fill pages nothing.
- `bridge` additionally runs one real one-turn Claude call (`--model
  <full-id>`) before writing anything, as proof the id exists — accepted
  only when the result event's `modelUsage` names that exact id.
- Nothing is written outside `fleet.db`; stdout is the only other surface
  (`status`/`model`/`previous`'s printed answer, `bridge`/`unbridge`'s one
  confirmation line).

**Reads.** `refresh` finds `claude` with `shutil.which` on its own `PATH`
(the same lookup `bin/orchestrator.harness_argv` uses at spawn) and spawns
nothing at all when every family's stored row already carries that
resolved path and `--version` string — a probe is a full model process, run
only when the build might actually have changed. `status`/`model`/
`previous` open the database read-only and return `None`/exit `1` rather
than raising or creating anything when the database or either table is
absent — they are a different style of reader from `fleet-depsd`'s
`StoreUnreadable`, by this plan's own design (D5): nothing downstream of
this plan exists yet to catch an exception.

**Boundaries worth restating here.** No code path in this file ever hands
a bare family name to anything that spawns a model — the family name is
used only inside the probe argv. No path here reads
`ANTHROPIC_DEFAULT_FABLE_MODEL` or its siblings, asks Anthropic's API, or
reads the CLI binary's own strings. `refresh` never runs on a schedule of
its own; plan 0262 is what wires one in.

`bridge`/`unbridge` run at a terminal, where `bin/orchestrator.notify()`'s
five channel variables are never set (a launchd plist sets them, not a
shell). `_require_owner`, once it has confirmed stdin is a terminal, calls
`bin/ownerchannel.py`'s `adopt()` to copy those variables out of the
installed watcher's plist before the command's own page, so a bridge or
unbridge run by hand still reaches the owner's phone (plan 0265).

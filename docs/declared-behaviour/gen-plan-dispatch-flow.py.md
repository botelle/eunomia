### docs/diagrams/gen-plan-dispatch-flow.py

declared

Generates the full reference diagram of the plan-dispatch flow, and writes it
beside the script as `plan-dispatch-flow.svg`. It is meant to be paired with
`check-svg-layout.py` for geometry validation.

**Input.** `config/dispatch-steps.json`, the list of the dispatch's steps (see
`docs/plan-steps.md`), read from the tree the script sits in or, failing that,
from the directory it is run in. Each step box takes its title and its actor mark
from the list's entry, by step `id`, and its rect carries `data-step="<id>"`.
Positions, sizes, body lines, notes, badges, host pills and arrows are drawn by
the script.

**Exit codes.**
- `0`: the diagram was written; `written` is printed.
- `1`: a box names a step `id` the list does not have, or a step of the list has
  no box (or fewer boxes than its `boxes` names); the message on stderr names the
  step. Nothing is written.
- Any other failure (an unreadable or malformed list) is a Python traceback, exit 1.

**Writes.**
- `plan-dispatch-flow.svg` beside the script. Nothing else.

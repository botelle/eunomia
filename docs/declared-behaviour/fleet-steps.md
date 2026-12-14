### bin/fleet-steps

declared

**Purpose.** Print the steps of a plan's dispatch, from the one list that holds
them, `config/dispatch-steps.json`. Read-only.

**Usage.** `fleet-steps list [--format text|json]`, and
`fleet-steps show --repo <owner/repo> [--format text|json] <plan path>...` or
`fleet-steps show --repo <owner/repo> [--format text|json] --pull-request <n> [--pull-request <n>]...`
(plan 0290). `fleet-steps follow [--since <RFC 3339 time>]` (plan 0291). Any other subcommand, flag or
argument is a usage error.

**Exit codes.**
- `0`: the list was valid and was printed. For `show`, a step whose record could not
  be read is reported `unknown` and the exit is still `0`.
- `follow` runs until SIGTERM or SIGINT and then exits `0`. It exits `2` for a bad or
  missing `--since` value or any other argument, `3` when another `follow` already runs
  for the same fleet directory, and `1` when the fleet directory cannot be read.
- `2`: a usage error (for `show`: no `--repo`, or both or neither of paths and
  `--pull-request`), or the list is invalid. An invalid list prints one line on
  stderr that names the entry, and nothing on stdout. The list is checked on every
  read. It is invalid when: the file is not JSON or is not `{"steps": [...]}`; a
  step lacks one of its seven keys or has a key beyond them; two steps share an
  `id`; an `id` does not match `^[a-z0-9]+(-[a-z0-9]+)*$`; `boxes` is empty;
  `lane`, `actor` or `strip` is outside its set; `stage` is neither `null` nor
  one of the ledger's seven stage names.

**Writes.**
- Standard output only. No file, table, event or forge write. `show` opens `fleet.db`
  read-only and runs `fleet-plan ledger` once per call. `follow` reads `work/logs/*.log`,
  `events.jsonl` and `fleet.db` (read-only) and writes only standard output; it holds an
  advisory lock on the fleet directory and calls neither `show` nor the ledger.

**Output shapes.**
- text (default): one line per step, tab-separated: `id`, `label`, `lane`,
  `actor`, `strip`, `stage` (`-` when the stage is `null`).
- `--format json`: `{"list_version": "<12 hex>", "steps": [...]}`. `steps` is
  the file's entries, unchanged and in order. `list_version` is the first 12 hex
  characters of the SHA-256 of the file's bytes, so a client can tell that the
  list changed.
- `show --format json`: `{"read_at": "<RFC 3339 UTC>", "list_version": "<12 hex>",
  "plans": [{"repo", "id", "filing_pull_request", "steps": [{"id", "state", "tries",
  "pull_request", "since"}]}]}`. `steps` holds every `always` step of the list in list
  order, then each `when-run` step that ran for the plan; a `never` step is not
  reported. `state` is one of `empty`, `running`, `waiting`, `completed`, `failed`,
  `skipped`, `unknown`. `tries` is an integer, `0` for `empty`. `pull_request` is a
  number or `null`. `since` is RFC 3339 UTC or `null`. With `--pull-request`, `id` is
  `null` and `filing_pull_request` is the number given. There is no free text: no
  reason, detail, model or seat name.
- `show` text (default): one line per step of each plan, tab-separated: the plan's id
  (`#<n>` for `--pull-request`), the step's `id`, its state, its tries.
- `follow`: one JSON line per step change, flushed:
  `{"ts", "repo", "plan", "step", "state", "pull_request"}`, plus `filing_pull_request`
  when `plan` is `null` (a change on a filing pull request whose plan is not on `main`).
  `ts` is the time on the line, event or row that caused the change (RFC 3339 UTC), `step`
  is an `id` of the list, `state` one of the seven words, `pull_request` a number or
  `null`. No free text: no detail, reason, argv or path. Without `--since` only what comes
  after the start is reported; with it, the changes at or after that time come first,
  oldest first. Which line gives which change is the table in `docs/plan-steps.md`.

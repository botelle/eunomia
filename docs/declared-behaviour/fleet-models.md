### bin/fleet-models

declared

**Purpose.** The single writer of per-repository "which runner fills which
agentic role" configuration (implementer, plan reviewer, code reviewer,
tester, and other named roles) in the fleet's shared database, with every
write mirrored to the event ledger for durability, and a reconstruction
routine able to rebuild the table from that ledger alone.

**Exit codes.**
- `0`: `list`, `get`, `set`, `disable`, `enable`, `policy show`,
  `policy denied`, `tiers`, `choices` all completed — including "no rows",
  "unchanged", and "already disabled/enabled" as normal outcomes; `policy
  check` and `policy diff` when nothing is denied; `policy preview` with no
  `blocked` row; `policy reseat` with no `blocked` or `mismatch` row
  (including "nothing to reseat").
- `1`: `set` given a runner name outside the known runner registry, an
  invalid position, or a value failing an internal check — including a
  Codex-harness runner at `tester`, refused by harness rather than by name
  so a new Codex model id needs no further change (plan 0240; owner,
  2026-11-16); the ledger
  append for a write failing (the whole write is rolled back — see the
  Records section for the durability convention this shares with
  `fleet-config`); `disable`/`enable` given a row that doesn't exist;
  `policy check`/`policy denied`/`policy diff`/`choices`/`policy preview`/
  `policy reseat` given an unknown runner or an unreadable/malformed
  `config/model-policy.json` (shipped, or — for `choices --policy` and
  `policy preview --candidate` — the second file named); `policy
  check`/`policy denied`/`policy diff`/`policy preview`/`policy reseat`
  (never `choices`, which checks the catalog separately first — see exit
  `2`) given an unreadable/malformed `config/model-catalog.json` (plus its
  pin); `policy reseat` given an unreadable/malformed `--promised-file`
  (missing one of the four keys a `"moves"` row must carry).
- `75`: `reviewers ... --launch` while an Auto slot holds (plan 0237). A read
  (no `--launch`) never exits `75`.
- `2`: `tiers` given an unreadable/malformed `config/model-catalog.json`
  (plus its pin) or a hash mismatch — the same defects `load_catalog()`
  names elsewhere as exit `1` — or a model the catalog lists in more than
  one of the four `class-*` groups, naming the defect (plan 0234; a model's
  tier must be unambiguous); `choices` given the same catalog defect (it
  reads `tiers()` for the `default` list). Also argparse's own exit code
  for malformed CLI arguments, as it is for every other subcommand.
- `4`: `policy check` names a runner a deny rule refuses at the given
  position (and, for the v2 schema, ordinal and declared paths) for the
  given repository, printing one `denied: ...` line per matching rule;
  `policy diff` names a changed file a `change`-or-`read` deny rule binds;
  `policy preview` finds one or more seats the candidate would leave with
  no model (`blocked`, plan 0247 D3); `policy reseat` leaves one or more
  seats `blocked` or reports a `mismatch` (plan 0247 D5).

**Writes.**
- Database: a configuration table (one row per repository, position, and
  ordinal — runner name and a disabled flag; rows are never deleted,
  removal is the disabled flag, and a disabled slot's ordinal is never
  reused) and an append-only change-audit table (one row per write: id,
  timestamp, actor, source, repository, position, ordinal, old/new runner,
  old/new disabled flag).
- Event `repo-model-changed` appended per config change, before the
  database transaction commits. `detail` carries the change id, source,
  position, ordinal, and old/new runner and disabled values — documented
  as never carrying a credential.
- Event `seat-access-changed` appended per reviewer-seat access change
  (`access set`), before the transaction commits. `detail` carries the
  change id, source, position, ordinal and old/new access — never a credential.
- Stdout: `list` prints one line per row; `get` prints one line per
  position with the resolved runner and which layer resolved it, or a
  marker if nothing resolves (an unresolvable runner name prints an error
  line to stderr rather than failing the whole command); `set` /
  `disable` / `enable` each print one confirmation line.
- An `auto-<tier>[:<runner>]` value (plans 0237/0264, `docs/auto-model-tiers.md`):
  `set` accepts it at `implementer`, `plan_reviewer`, `code_reviewer`,
  `style_reviewer` and `lane_reviewer` (plan 0264 wired all five); every
  other position refuses it, exit `1`, writing nothing. At a reviewer
  position `set` also refuses it unless the deployed talos contract lists a
  `fleet-models reviewers … --launch` entry (checked by argv, not just the
  flag: the entry's argv must start with `reviewers`).
- Each `reviewers … --launch` call that resolves an Auto slot appends one
  `auto-resolved` event (plan 0264 D6; see `SPEC.md`), before returning.
  `detail` carries `position`, `ordinal`, `tier`, `preferred`, `runner`,
  `model`, `next_reset` and `skipped` — never a credential. A read
  (no `--launch`) emits nothing. A failed append is logged to stderr and
  never stops the launch: the resolved runner is still returned and the
  hold row is still cleared.
- `reviewers <repo> <position> --json` adds `"auto"` (the stored value) to an
  Auto slot, and prints one that would hold with `"runner": null`, `"model":
  null` and `"held"` (`tier`, `reasons`, `next_check`). It writes and pages
  nothing. With `--launch` it also writes or clears the slot's `auto_hold` row,
  pages once per hold episode, and on a hold prints `{"held": [...]}`. A failed
  page is logged to stderr and does not change the exit code.
- `set`, `disable` and `enable` delete the `auto_hold` rows of the seat they
  change, in the same transaction (a `default` write: of every repository
  inheriting it), only when that table has the expected schema.
- `policy check` prints `allowed` or one `denied: ...` line per matching
  rule; `policy denied --json` prints `{"whole_repo", "read", "change",
  "rules"}` for the runner/position/repository (v1: all empty); `policy
  diff --files-from <file|->` prints `allowed` or `denied: <file>: ...`
  for the first changed file a rule binds (v1: always `allowed`); `policy
  show --json` prints `{"policy": <the parsed config/model-policy.json>,
  "catalog_groups": <the catalog's groups>}` — the catalog half is read and
  reported whatever the policy's own version is, which is what lets `policy
  show` prove the vendored catalog itself loads clean even while the
  shipped policy stays `v: 1`.
- Reads, never writes, `config/model-catalog.json` and its sibling
  `config/model-catalog.pin.json` (a vendored, hash-pinned copy of
  operator/modeltiers's `catalog.json`) whenever the policy is `v: 2` — a
  v2 deny's model group is defined there, not in the policy file — and
  always for `policy show` (above) and for `tiers` (below), whichever
  version the policy is.
- `tiers [--json]` (plan 0234) prints the catalog's four `class-*` groups
  (Complex, General, Focused, Light), each model mapped to every
  `bin/orchestrator` `RUNNERS` entry that declares it, catalog order; a
  catalog member with no runner prints with no runners listed (`[]` in
  `--json`), and a `RUNNERS` entry whose model is in none of the four is
  printed separately as unclassified. `--json` prints `{"catalog":
  {"commit", "sha256"}, "tiers": {"complex": [...], "general": [...],
  "focused": [...], "light": [...]}, "unclassified": [...]}`. No database
  connection is opened, the same as `policy`.
  A `RUNNERS` entry that `follows` a Claude family (plan 0262 D2) and whose
  own model the catalog does not (yet) carry is walked back through
  `fleet-families previous`, at most five steps, to the nearest catalogued
  predecessor, and listed under THAT model's tier instead of unclassified:
  its `runners` entry gains an `"as": "<predecessor id>"` key (text output:
  `name (as <predecessor id>; not in the catalog)`), and `check_policy`/
  `denied_paths`/`diff_allowed` judge it by that same predecessor id. No
  catalogued predecessor found: unchanged, member of every group and
  unclassified. A runner with no `follows` is never walked.
- `choices <repo> <position> [--ordinal N] [--policy PATH] [--json]` (plan
  0247 D2) prints, read-only, whether this seat offers each `RUNNERS` entry:
  its own type (`write`/`read`/`docs`/`null`, plan 0247 D1), default tier,
  stored runner, and one row per runner — `runner`, `model`, `harness`,
  `tier`, `offered`, and, when not offered, `reason: {"kind": "type"|
  "policy", "text"}` (`type` when the seat's own spawn program could not
  start it at all — `validate_runner` for implementer/reviewer positions,
  and, at `tester`, BOTH membership in `bin/fleet-lane`'s adapter table AND
  `validate_runner` (which still refuses a Codex or muse runner there even
  though each has its own adapter table entry — plan 0240; no muse tester
  spawn path yet), membership in `bin/fleet-triage`'s `ADAPTERS` at
  `mediator`/`followup_triage`; `policy` when a deny rule refuses it;
  `type` wins when both apply) — plus
  `default`, the offered runners of the seat's default tier, catalog order.
  `--policy PATH` judges against that file instead of the shipped one
  (never written to, and never read by anything but this flag and `policy
  preview --candidate` below). Writes nothing, ever.
- `policy preview --candidate PATH [--json]` (plan 0247 D3) prints
  `{"rows": [...]}` — one row per seat (across `'default'` and every
  repository in `config/repos.conf`) whose offered set (above) differs
  between the shipped policy and `PATH`: `outcome: "narrowed"` (stored
  runner still offered; `dropped` lists what is not), `"widened"` (`added`
  lists the gain), `"moves"` (stored runner dropped; `to` is the first
  still-offered runner of its default tier), or `"blocked"` (that list is
  empty too, or the repository's own row at this ordinal is disabled, so
  `policy reseat` could write no effective override there either way). An
  Auto seat is listed only as `blocked`, with `reasons` per member, when no
  member of its tier is left; `policy reseat` reports the same and leaves it.
  Reads `repo_model` via `active_ordinals`/`_raw_stored` — not `resolve`,
  which would refuse a row the CURRENT policy denies instead of reporting
  it as the seat to move — and writes neither `repo_model` nor
  `repo_model_change`; `connect()`'s own schema-create, WAL-enable and
  migration still run, as for every subcommand that opens the database.
- `policy reseat [--dry-run] [--promised-file PATH] [--json]` (plan 0247
  D5) moves every seat the SHIPPED policy denies to the first still-offered
  runner of its default tier, writing through `set_runner` (actor/`--actor`,
  source defaulting to `fleet-models`) exactly as `set` would, and printing
  `[{"repo", "position", "ordinal", "outcome": "moved", "old_runner",
  "new_runner"} | {"outcome": "blocked"} | {"outcome": "mismatch",
  "would_set", "promised"}]` — `blocked` for an empty default-tier list OR
  a repository whose own row at this ordinal is disabled (its soft-delete,
  plan 0048, leaves nowhere to write an override that would not stay
  invisible behind that same flag). Never widens: a seat the policy still
  allows is untouched whatever its tier, and a seat refused for a reason
  other than the policy (an unstartable tool, an unknown runner) is left
  for a human. `--promised-file PATH` (a `policy preview`-shaped JSON file)
  makes a live move that disagrees with a `"moves"` row there a `mismatch`
  instead of a write — the cross-check `bin/fleet-watch`'s own reseat sweep
  uses against the digest-keyed record its comment sweep leaves (plan 0247
  D4). `--dry-run` writes nothing and reports what it would do.
- No forge object; no subprocess beyond loading sibling modules in-process
  (not `subprocess`).

`UNDECIDED:` unlike `fleet-ci`, this file does not wrap its database
operations in a caught, dedicated exit path — a locked or corrupt database
would surface as an unhandled exception rather than a documented exit
code.


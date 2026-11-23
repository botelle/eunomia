# The model policy file

*Plan 0155 (v1); plan 0198 (v2, path-scoped groups and the catalog);
ADR-0026 §2 (as amended 2026-10-24); ADR-0031; ROADMAP item B1 (was row 22).*

`config/model-policy.json` is a reviewed file that denies a group of models at
positions for a group of repositories. It changes only by a reviewed pull
request: `fleet-models policy` has no write verb and nothing else writes it.
The shipped copy has **no deny rules**, so it changes nothing that runs today.

**Two schemas coexist.** `v: 1` is plan 0155's: model groups are defined
inside the file, and a repo group names whole repositories only. `v: 2` is
ADR-0031's: model groups come from a shared, vendored catalog, a repo group
may scope itself to paths, carry a `tier` or be `critical`, and a deny may say
whether it covers reading as well as changing. **The shipped file stays v1
until a follow-up plan retires it** — `tests/lane/test_0155_*` pins the v1
shape, and a src pull request may not touch `tests/lane/**` (ADR-0014 §1), so
no v2 policy (such as a path-scoped loyalty rule) can be written here before
that lane test is rewritten from an updated declared behaviour.

## v1 — the shipped shape

```json
{ "v": 1, "model_groups": {}, "repo_groups": {}, "deny": [] }
```

- **Model group**: any of `runners` (names in `RUNNERS`), `families`
  (`Runner.family`), `provenance` (`Runner.provenance`). A runner is in the group
  if it matches any.
- **Repo group**: `{"repos": ["operator/x", ...]}` or
  `{"all_except": ["<repo group>", ...]}`. `all_except` exists so "every
  repository except the bakeoff ones" includes a repository created tomorrow;
  a list of today's repositories would leave a new one allowed, which fails
  open for the rule that needs to fail closed.
- **Deny rule**: `{"models": "<group>", "repos": "<group>", "positions":
  [<position> | "*"], "why": "<text>"}`. `why` is required and printed in every
  refusal.
- There are no allow rules and no precedence: whatever no deny matches is
  allowed, including a runner added after the policy was written.
- **A v1 file using a v2-only feature is refused naming v2**, not with the
  generic "unknown key" message every other stray key gets: a repo group's
  `paths`/`tier`/`critical`, a deny rule's `covers`, or a position written as
  a seat (`code_reviewer#1`) — each of those exists only in v2.

## v2 — path-scoped groups and the catalog (ADR-0031)

```json
{ "v": 2,
  "repo_groups": {
    "loyalty-core": {"repos": ["operator/loyalty"], "paths": ["core/**"],
                      "tier": 2, "critical": true}
  },
  "deny": [
    {"models": "class-complex", "repos": "loyalty-core", "positions": ["*"],
     "covers": "read", "why": "..."}
  ]
}
```

- **Model groups come from `config/model-catalog.json`**, not from this file
  (see below) — a v2 `deny.models` names a group the catalog defines, never a
  group defined here (`model_groups` is an unknown key in v2).
- **Repo group**: `{"repos": [...], "paths"?: [...], "tier"?: 0-3,
  "critical"?: bool}`, or `{"all_except": [...]}` with none of those three.
  `paths` absent means the whole repository, as in v1. A glob uses
  `bin/fleet-style`'s `match()` (`**` is whole segments; `*`/`?` stay in one
  segment) and may not be absolute, empty, hold a `.`/`..` segment, or carry a
  `"`, a backslash, or a control character.
- **A deny says what it covers**: `"covers": "change"` refuses a diff
  touching the group's paths; `"covers": "read"` refuses that model **all**
  work on the repository, whatever paths its own work touches — a read deny
  is what the fleet gives a model, not a view into one checkout (ADR-0031
  §2, as amended). `change` always includes every `read` glob.
- **A `positions` entry** is `"*"`, a bare position, or one seat of it,
  `<position>#<ordinal>` (a positive integer; the position must not be a
  singleton — `implementer#1` is refused, since `implementer` has only one
  seat already).
- **A minimum model class is an ordinary deny**, not a new key: write it as a
  deny on `{"all_except": ["class-complex"]}` (or the classes at and above the
  minimum). An unclassed model is below every minimum, because `all_except`
  contains it.
- **Most restrictive wins.** Work touching several groups is held to every
  matching rule; a whole-repository rule outranks a path-scoped one, and a
  `read` rule outranks a `change` rule.
- **`all_except` over a path-scoped member fails closed**: a repository is in
  the `all_except` group unless a *listed* group names it with no `paths` (the
  whole repository). A path-scoped listed group only carves its own paths out
  of the `all_except` group; it can never remove the whole repository.
- **`tier`** is `PROVENANCE.md` §3's risk tier, not plan 0193's Auto
  capability tiers — the capability ladder is the catalog's `class-*` groups,
  so this file never says "tier" for it.

## The catalog (`config/model-catalog.json` + `.pin.json`)

Model groups live in operator/modeltiers's `catalog.json`
and are vendored here, pinned by commit and sha256, exactly as
`PROVENANCE.md` is — a byte copy, never hand-edited or regenerated in this
repository. The next copy comes from that repository's publish job, as a
mechanical pull request. Shape:

```json
{ "v": 1,
  "models": {"<full-version-id>": {"family": "claude", "provenance": "us-hosted"}},
  "groups": {"<name>": {"families": [], "models": [], "provenance": []},
             "<name2>": {"all_except": ["<group>", "..."]}}}
```

A group is a selector (`families`/`models`/`provenance`, any combination) or
exactly `{"all_except": [...]}`. `{"all_except": []}` is every catalogued
model, so a restricted group fails closed for a model added later.
`fleet-models` checks the copy's sha256 against the pin on every load, and
refuses — naming the defect — on a missing or malformed file or pin, a hash
mismatch, an unknown `v` or key, an unclassed provenance (not one of the eight
`PROVENANCE_CLASSES` read from `bin/orchestrator`, never retyped), a group
mixing `all_except` with a selector, a group naming an undefined group, an
unknown model id, a family no catalogued model has, or an `all_except` cycle.
**It is read only when it is actually needed**: a v2 deny's `models` names a
catalog group, so set/resolve/`check_policy`/`policy check`/`policy denied`/
`policy diff` read it only while the shipped policy is `v: 2` — while it ships
`v: 1`, as it does today, none of those touch the catalog at all, and a broken
catalog cannot refuse them. `policy show --json` is the one exception: it
reads and reports the catalog's groups regardless of the shipped policy's own
version (see below), which is also what proves the vendored copy loads clean
even while `v: 1` ships.

**A runner whose model the catalog does not carry is a member of every
group** (never a fallback to `Runner.family`/`Runner.provenance`) — an
uncatalogued model must not slip past a rule written against the catalog.

## Where it is enforced

1. **Set**: `set_runner()` passes the repository and the ordinal it is about
   to write (computed before the check, never a default of 1 — a
   seat-specific deny judged against the wrong seat would let a refused model
   into seat 1) to `validate_runner()`.
2. **Resolve**: `resolve()` does the same with the real repository and
   ordinal, so a row that got into the table another way still refuses.
3. **Spawn**: `route_implementer()` in `bin/orchestrator` calls
   `fleet-models`' `check_policy()` on the final runner and the plan's
   `repo:` after the override is applied. It sits after the override because
   `resolved_implementer_env()` returns early when `EUNOMIA_IMPL_RUNNER` is set,
   so the bakeoff one-liner would otherwise never reach `fleet-models`. A plan
   with no `repo:` is treated like `default`. (v2 path-scoped rules at
   `implementer`: see below.)

### Where the implementer's paths are known (plan 0203)

The implementer spawn is where a plan's own declared paths (`fleet-plan`'s
`parse_list_field(fm_raw, "paths")`, read from the plan's raw front matter —
**never** `read_plan()`'s front-matter dict, which turns a block-style
`paths:` list into `""`) first become visible to a policy check. Before that
point, `check_policy` only ever ran with `paths=ALL` — the strict case — so
this is also the first place a path-scoped `change` deny is judged against
anything narrower than the whole repository.

`route_implementer()` judges a read or whole-repository deny FIRST, straight
off `denied_paths()`, and refuses on either without ever consulting the
plan's declared paths — **a read deny is never judged by paths**, at this
site or any other: the fleet does not hide part of a checkout, so a model
given any work on a repository is given all of it (ADR-0031 §2 as amended).
Only once neither applies does it ask whether the repository is `critical`
(`fleet-config get autonomy`, plan 0105); only there does a `change` deny get
judged against the plan's declared paths rather than held strict. An
`autonomous` repository, or one whose class could not be read, stays strict
— nothing yet checks the merged diff against a change deny there (the
follow-up belongs in `bin/fleet-merge`).

**A declared lease is what the plan SAYS, never what the run did.**
`route_implementer()` never reads a diff, a worktree, or anything the session
touches — only the plan's own `paths:` front matter, at spawn, before a
session exists to touch anything. A plan with no `paths:` line, or an empty
one, is an unknown lease and stays strict, the same as `paths=ALL`: silence
is never read as permission.

When a `change` deny still binds the runner after all of that — reachable
only on a `critical` repository whose declared paths happened to avoid it —
`route_implementer` says so twice: a line in the implementer's own prompt
naming the globs, and a pull-request comment once the marked pull request
exists, so the reviewers and the owner's merge (ADR-0019 §1) know what to
hold the diff against.

### `check_policy`'s `paths` argument

`check_policy`/`matching_rules` take `paths=ALL` by default — meaning the
paths are unknown, so the work is held to **every** group of the repository,
path-scoped or not. **"No paths given" never means "no path-scoped rule
applies"**: every existing caller passes no paths, and reading that as
permissive would quietly turn off each path-scoped rule. Given a real list of
paths (concrete, or a declared lease glob), only the `change` groups those
paths touch apply. **A `read` rule never consults `paths` at all, at any
position** — not just `denied_paths()`, which never takes the work's own
paths as an argument in the first place, but `check_policy`/`matching_rules`
too: a read deny binds all work on its repository, whatever paths that work
touches (ADR-0031 §2 as amended), so `policy check --path api/**` for a
model denied read on `core/**` still prints `denied`, not `allowed`.

**At `set`/`resolve`, `implementer` ignores a path-scoped `change` rule**
(judges whole-repository ones, and every `read` rule, instead), because the
implementer's own spawn check judges the path-scoped `change` ones against
the plan's declared paths, on a `critical` repository (plan 0203, see
above) — a `read` rule needs no paths to judge, so there is nothing for that
spawn check to defer. **Every other position is held to a path-scoped
`change` rule as if it bound the whole repository**, because no caller
there knows the work's paths yet — the strict reading, not a permissive
one, until each caller is updated.

### The `default` row

At set time `default` is treated as a member of every `all_except` group and of
no `repos` group, so a runner denied anywhere "except the bakeoff repositories"
cannot become the owner default. At resolve time the real repository is checked,
so a `default` row denied for one repository refuses there.

## Reading it

```
fleet-models policy check <repo> <position> <runner> [--ordinal N] [--path P ...]
                                                       # "allowed" (0) or one
                                                       # "denied: ..." line per
                                                       # matching rule (4)
fleet-models policy denied <repo> <position> <runner> --json
                                                       # {"whole_repo", "read",
                                                       # "change", "rules"} —
                                                       # v1: all empty
fleet-models policy diff <repo> <position> <runner> --files-from <file|->
                                                       # "allowed" (0), or the
                                                       # first denied file (4)
                                                       # — v1: always allowed
fleet-models policy show --json                        # the parsed policy
                                                       # plus the catalog's
                                                       # groups (both v1 and
                                                       # v2 — proves the
                                                       # vendored catalog
                                                       # itself loads clean)
```

Consumers (not this plan's lease): plan 0203 wires `check_policy`'s `paths`
into the implementer's spawn check — see above; no restricted view is built,
since a read deny refuses the whole repository instead (ADR-0031 §2 as
amended; closed plan 0199 tried a view and dropped it). Plan 0200 reads
`tier_groups()`; plan 0201 reads `critical_globs()` and `diff_allowed()` at
merge. No reviewer or tester spawn site passes paths yet.

## Not in this file yet

The ADR-0026 §6 open-weights box stays in `check_open_weights_box()`. Moving it
here would turn an always-on control into a never-on one until a box rule is
written; that is its own plan. Nor does lynceus filter what it offers: a set the
policy refuses fails with the rule's text.

Follow-ups: the plan retiring v1 and shipping the first v2 policy (after the
test lane rewrites its 0155 contract test); plan 0199 (spawn paths, the
restricted view); plan 0200 (tiers); plan 0201 (critical merge); the
hosted-runner plan's first deny rule; lynceus offering only what the policy
allows; the box moving into the file.

## Proving the alarm

**v1 (2026-10-27).** With `validate_runner(runner, position, repo)` in
`set_runner()` reverted to `validate_runner(runner, position)` in a scratch
edit, `tests/test_model_policy.py` went from 20 passing to **16 failed, 4
passed** — the deny, all_except, default and defect-on-set tests all failed.
Restored afterwards.

**v2, "no paths" made permissive (2026-11-16, re-run after round 2's
fixes).** With `matching_rules`'s `paths is ALL` branch changed to skip
every rule instead of matching it (so "paths unknown" became "nothing
applies"), `tests/test_model_policy.py` and `tests/test_model_catalog.py`
went from 73 passing to **9 failed, 64 passed**: the
all_except-over-path-scoped-member (both the read and the change-rule
variant), implementer-ignores-path-scoped, implementer-is-not-exempt-from-
a-read-rule, read-rule denied_paths/diff_allowed, minimum-class,
uncatalogued-runner and seat-ordinal tests all failed. Restored afterwards.

**v2, the catalog lookup replaced by a provenance-style fallback
(2026-11-16, re-run after round 2's fixes).** With
`_model_in_catalog_group`'s uncatalogued-model branch changed from "member
of every group" to "member of no group" (what a fallback to
`Runner.provenance` would effectively do, since an uncatalogued model has
no catalogued provenance to check against a catalog group), the same two
files went from 73 passing to **3 failed, 70 passed**: the
uncatalogued-runner-refused test, the minimum-class test, and
`test_uncatalogued_model_is_in_every_group` all failed. Restored afterwards.

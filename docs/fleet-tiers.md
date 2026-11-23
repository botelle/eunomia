# fleet-tiers — a repository's tiers.yaml, generated from the model policy

*Plan 0200; ADR-0031 §5.*

Where `config/model-policy.json`'s repository groups name a repository's
paths, that repository's `tiers.yaml` is generated from the policy and
checked against it — never edited by hand (ADR-0031 §5). `bin/fleet-tiers`
is both halves: it produces the bytes, and it tells a reviewer whether a
checkout's copy still matches them. It never writes into the product
repository, never commits, never pushes, and never opens a pull request —
the owner opens that PR to the product repository, by hand or through
deskapp, with the bytes this program printed.

## The header

Every generated file starts with exactly three lines, byte for byte:

```
# generated-by: operator/eunomia bin/fleet-tiers. Do not edit; change config/model-policy.json and regenerate.
# policy-commit: <40 hex>
# body-sha256: <64 hex>
```

- **Line 1** is a constant. operator/loyalty's own CI (loyalty plan 0003)
  parses it, so it never changes shape without a change on that side too.
- **`policy-commit`** is `git log -1 --format=%H -- config/model-policy.json`
  in the eunomia checkout `fleet-tiers` runs from. A dirty
  `config/model-policy.json` refuses generation outright (exit 1) rather than
  naming `HEAD` — a header naming a commit the bytes did not come from would
  be worse than no header.
- **`body-sha256`** is the sha256 of every byte after line 3. `check` uses it
  to tell a hand-edit (the body no longer matches its own header) apart from
  policy drift (the body is self-consistent, but is not what the policy
  generates today).

## The body

```
default_tier: <n>

paths:
  - path: "<glob>"
    tier: <n>
```

- `default_tier` is the highest `tier` of every whole-repository group (no
  `paths`) naming the repository. No such group: `generate` refuses (exit 1)
  rather than invent a default nobody chose.
- `paths` has one entry per glob of a path-scoped group with a `tier`. A glob
  named by two groups takes the higher tier (PROVENANCE.md §3: the most
  restrictive wins). Entries are sorted by tier descending, then glob
  ascending. No path entries is `paths: []`.
- Regenerating an unchanged policy is a byte-for-byte no-op.

No YAML parser is used anywhere in this program, and it adds no dependency:
`generate` is string assembly, and `check` compares bytes and the three
header lines exactly. A parser would accept a reordered or re-quoted file as
equal to the one it replaced, and the contract this file makes with its
reader (and with loyalty's CI) is about bytes, not about anything a parser
would treat as equivalent.

## The two verbs

```
fleet-tiers generate <owner/repo> [--out FILE]   prints the tiers.yaml bytes
                                                  to stdout, or writes them
                                                  to FILE — nothing else

fleet-tiers check <repo-checkout> [--repo owner/repo]
                                                  compares <repo-checkout>/
                                                  tiers.yaml against what
                                                  generate would produce now
```

`check` reads the repository from the checkout's `origin` remote when
`--repo` is not given. Exit codes:

- `0` — in sync. A different `policy-commit` with an identical body is still
  in sync, printed as a note: a policy commit that changed nothing for this
  repository is not drift.
- `3` — drift, printed as `drift: <kind>`: `missing` (no file), `header` (the
  three lines are not exactly the shape above), `hand-edit` (the body's
  sha256 does not match the header's), or `policy` (the body is
  self-consistent but is not what the policy generates today).
- `1` — the policy or catalog is refused, the repository cannot be decided,
  or the checkout cannot be read.
- argparse's own `2` for malformed arguments.

## Proving the alarm

**2026-11-16.** With `check`'s body-sha256 comparison short-circuited to
never fire (`if False and hashlib.sha256(...) != ...`), the hand-edit test
(`test_check_hand_edit`) failed: a tampered body that still parsed with the
old header fell through to the `policy` drift path instead of being caught
as `hand-edit` — `tests/test_fleet_tiers.py` went from 16 passing to
**1 failed, 15 passed**. Restored afterwards.

## Follow-ups

- The owner's first generated `tiers.yaml` pull request to operator/loyalty —
  that needs a whole-repository group for loyalty with a `tier` added to
  `config/model-policy.json` first (ADR-0031 §5; `generate` refuses without
  one).
- Deskapp opening that pull request, rather than the owner doing it by hand.

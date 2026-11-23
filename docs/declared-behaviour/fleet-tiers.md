### bin/fleet-tiers

declared

**Purpose.** Generates a repository's `tiers.yaml` from
`config/model-policy.json`'s repository-group tiers (ADR-0031 §5), and checks
an existing `tiers.yaml` against what the policy generates today. It never
writes into the repository it generates for, never commits, never pushes,
and never opens a pull request.

**Exit codes.**
- `0`: `generate` produced its output (to stdout or `--out`); `check` found
  the checkout's `tiers.yaml` in sync with the policy (a different
  `policy-commit` with an identical body still counts as in sync, and is
  printed as a note).
- `1`: the policy or catalog is refused (malformed, a dirty
  `config/model-policy.json`, not a git repository, no whole-repository
  group with a `tier` for the given repository), the repository cannot be
  decided (no `--repo` and the checkout's `origin` remote does not parse),
  or the checkout cannot be read.
- `3`: `check` found drift, printed as `drift: <kind>`: `missing` (no
  `tiers.yaml`), `header` (the first three lines are not exactly the
  generated shape), `hand-edit` (the body's sha256 does not match the
  header's), or `policy` (the body is self-consistent but is not what the
  policy generates now).
- argparse's own `2` on malformed arguments.

**Writes.**
- Stdout: `generate` prints the full `tiers.yaml` text (header plus body)
  when `--out` is not given; `check` prints `in sync` (plus an optional
  `note: ...` line) or `drift: <kind>`.
- `--out FILE`: `generate` writes the same text to `FILE` instead of stdout.
  No other file, anywhere, is ever written.
- No forge object; no subprocess beyond `git` in the eunomia checkout it
  runs from (reading `config/model-policy.json`'s commit and clean state)
  and, for `check` without `--repo`, in the checkout it is pointed at
  (reading the `origin` remote URL).

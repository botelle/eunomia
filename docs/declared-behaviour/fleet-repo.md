### bin/fleet-repo

declared

**Purpose.** Subcommands (`list [--check]`, `enable`/`disable <owner/repo>
[--enforce] [--dispatch] [--no-orphan-scan]`, `check <owner/repo>`) recording,
in a flat config file, which repositories the fleet is enrolled to act on
for two independent concerns: a local pre-push hook and eligibility for
automated merge dispatch. A third flag records that the daily orphan scan
leaves a repository out. Only that scan acts on it, and it never stands
alone: a row is itself enrolment for every other reader of the file, so a
row carrying only this flag is rejected as unparseable, `enable` does not
record it for a repository with no other flag, and `disable` clears it
along with the last other flag. (There is no test-lane
consent flag: every
repository has a tester, ADR-0013; a row still carrying the retired
`extlane`/`no-extlane` token is read without error and the token dropped on
the next write.) It never itself grants dispatch — it records
intent, and for the hook concern, triggers hook installation; a separate
live check decides dispatch eligibility at run time.

**Exit codes.**
- `0`: `list` with no config errors; `enable`/`disable` completing the
  requested flags; `check` reporting the repository eligible.
- `1`, grouped: `check`/`list --check` finding a protection rule that
  actively blocks dispatch eligibility; `list` when the config file had
  one or more unparseable lines (still prints what it could read);
  `enable --no-orphan-scan` for a repository that carries no other flag;
  `enable --enforce` when no local checkout exists at the derived path,
  or the hook-installer subprocess exits non-zero; `enable`/`disable`
  called with no flag named, or an owner/repo argument
  not in that shape.
- `2`: `check` (and `list --check`) when eligibility could not be
  determined at all (the resolver or its broker unreachable, a sealed
  credential store, a failed forge call) — deliberately never conflated
  with a refusal, since eligible/refused/undeterminable are three
  different answers.
- argparse's own exit 2 on malformed CLI arguments.

**Writes.**
- One line per enrolled repository in a flat config file, written
  atomically under a lock; a flag is written only when true.
  Any previously unparseable line is carried through verbatim rather than
  dropped on rewrite.
- `--enforce` shells out to a separate installer against the repository's
  local checkout; `fleet-repo` itself never touches the checkout's hook
  directory, only records success or failure.
- No forge object is created or modified — the dispatch/check paths only
  read a protection verdict.
- No event, no database table, no subprocess signal.
- Stdout: per-repository listing lines, a post-enable summary, and
  `check`'s eligible/refused/undeterminable line.


### bin/fleet-cli-canary

declared

**Purpose.** Checks a not-yet-linked codex-cli binary against everything the
fleet asks of it before the owner relinks `/opt/homebrew/bin/codex` to it:
its `--version` differs from the linked CLI's, every flag the fleet's codex
runners pass is present in `<candidate> exec --help`, the candidate starts
and answers a one-line prompt under the tester sandbox profile, the
installed reviewer sandbox profile, and with no outer profile at all, and
one real test lane (a fixed plan and sha) runs against it with its usage
compared to a recorded baseline. `codex --startup-only` runs the flag and
start-up checks alone and is allowed on the linked CLI itself, as a positive
control. It never relinks, installs, upgrades or downloads anything, posts
or pushes nothing, opens no pull request, and runs no review.

**Exit codes.**
- `0`: every step that ran passed.
- `1`: a step failed — the report names which one. This covers a failure of
  step 4's own work too (a `git archive`/extraction failure, or the pinned
  plan file missing at the pinned sha): the fixed sha not existing or not
  extracting is a failure of the lane this step runs, not a usage error, so
  it is reported and paged like any other step fail — never silently
  discarded after steps 1-3 already ran and spent their vendor turns.
- `2`: a refusal before any step runs (the candidate is not executable, its
  `--version` or `exec --help` could not be read, `config/cli-canary.json`
  is missing or unreadable, or the candidate is the same file as, or reports
  the same version as, the linked CLI), or argparse's own exit on malformed
  arguments. `config/cli-canary.json` is read and validated up front, before
  step 1, so a broken config is caught before any step runs rather than only
  once step 4 is reached.

**Writes.**
- `<work root>/canary/codex/<candidate's own version>.json`: every step's
  outcome, the lane's usage, and the elapsed time.
- A page through the orchestrator's `notify`, once per run that reaches a
  pass or a fail, naming the version, the first failed step on a fail, and
  any startup probe left `skipped` even on a pass (so a clean pass is never
  read as "every check ran" when one did not).
- A `mkdtemp` scratch directory per start-up probe and per lane run, removed
  before the process exits; nothing under the candidate's own path, nothing
  under `/opt/homebrew/bin/codex`, no branch, no pull request, no lease, no
  `fleet.db` row.

**Shape.** The report's `steps` holds `version` (`pass`/`fail`/`skip`),
`flags` (`checked`, `missing`), `startup.tester` / `startup.reviewer` /
`startup.writer` (`pass`/`fail`/`skipped`, the last only for the reviewer
profile when it cannot be confirmed to grant the one write it needs), and
`lane` (`pass`/`fail`, `usage`, `baseline`). The `writer` probe runs with no
outer sandbox profile AND the real `writer_argv`'s own flags, never the
tester argv's — it exists to start-up-test the actual unconfined writer
invocation, not a tester-flavoured one. `brew` names whether the codex
cask is still installed (D3's upgrade procedure assumes it is not).


# CI lanes

There are two lanes, both in `.forgejo/workflows/`.

- **The suite** (`ci.yml`, `CI / tests`): every test, the `bin/` parse check and
  the typecheck. It takes about four minutes. It runs on every push except one
  whose changed paths all match `paths-ignore`.
- **The fast lane** (`plans.yml`, `Plans / lint`): runs on pushes that touch
  `plans/**` or `docs/adr/**`. It runs `fleet-plan lint` and the suite tests that
  read those trees, in seconds. Its status context is unchanged, so Minos and
  `dispatch-review.py` read it as before.

## The rule

**A path leaves the suite only with every suite check that reads it.**

`plans/**` satisfies it: `fleet-plan lint` is what `test_repo_plans_are_valid`
runs, and the other tests that read the live `plans/` run in the fast lane.

`docs/adr/**` satisfies it: the only suite tests that read real ADRs are
`tests/test_adr_status.py` and
`tests/test_orchestrator_session.py::test_the_zone_rule_matches_the_documented_rule`,
and both run in the fast lane. An ADR-only change therefore gets a real
`Plans / lint` green, and a red unrelated test can no longer block it.

The rest of `docs/` does not satisfy it, so it stays in the suite:
`tests/test_fleet_cr.py` executes every fenced block in `docs/launch-preamble.md`
and `tests/test_fleet_heartbeat.py` executes `docs/takeover.md`. A docs-only push
with a broken command would skip the suite, merge on a green, and surface as a red
`main` under the next author.

## One list

`COVERED_BY_THE_FAST_LANE` in `tests/test_ci_workflow.py` maps each ignored prefix
to the suite tests the fast lane runs for it. `plans.yml` reads that list with
`python3 tests/test_ci_workflow.py --fast-lane-tests`, and
`test_nothing_the_suite_reads_is_ignored_by_ci` fails, naming file and line, when a
test reads a real file under an ignored prefix and is not on the list. It compares
full prefixes, never directory roots.

**How a real read is told from a fixture** (plan 0274). The guard decides per
path expression, not per function. A hit is a fixture only when the root of its
own path expression is a tmp name (`tmp_path`, `tmp_path_factory`, `tmpdir`,
`mkdtemp`, `TemporaryDirectory`): the leftmost operand of the `/` chain, or the
receiver of the call. A hit in a scope anchored to the repository (it names
`ROOT`, `REPO_ROOT` or `__file__`) is otherwise a real read, even when the same
function also takes `tmp_path`. A shape the guard still misreads goes in
`NOT_A_REAL_READER`, keyed by node id with a one-line reason; the guard fails on
an entry that no longer produces a hit. The detector is not narrowed to drop it.
It does not see `BIN`-anchored reads, `joinpath` on a repository root or
`os.path.join`.

To move another path out of the suite: add the glob to `paths-ignore` and
`plans.yml`'s `paths`, and list the tests that read it.

## When a test run is red

`tests/conftest.py` prints two things into the `tests` step's log, from hooks
that run in the pytest controller only (plan 0245):

- `RANDOMLY_SEED=<seed>` — pytest-randomly's seed for the whole run, on every
  run, green or red. Nothing prints under `-p no:randomly`.
- for each xdist worker that had at least one failure, a section headed
  `ORDER <worker>` (`<worker>` is `gwN`, or `main` when the suite ran without
  `-n`) listing that worker's node ids from its first test to its last failed
  one, one per line, the failed ones prefixed `FAILED `. A worker with no
  failure prints nothing, and collection errors are not in the list — they
  are not tests.

To replay one worker's run locally: take its `ORDER` section's node ids, in
order, and run
`.venv/bin/python -m pytest -p no:randomly <ids>`
(pytest runs node ids in the order given). That reproduces an order-dependent
test. It does not, by itself, reproduce two tests sharing something outside
the process — a port, a fixed path, a launchd label — nor the concurrency
hazard the `concurrency:` comment above `ci.yml`'s revert trigger describes;
telling those apart is what plan 0113 D5's trigger, and the `tests` step's
own "WHEN A RUN IS RED" comment, already walk through. With the seed and the
`ORDER` section recorded in the log, step 1 of that comment's checklist no
longer needs a second CI run to get the seed from — it is already there.

What this does not see: a module global fixed at import (nothing here
watches module state — see `tests/conftest.py`'s module docstring and plan
0245's own Boundaries for why not), and an environment or signal change made
outside the window a test's own setup/teardown covers, such as by a thread a
test left running or a fixture of wider scope. A failure whose cause is one
of those will still leave a correct, replayable order — it just will not be
explained by replaying it alone.

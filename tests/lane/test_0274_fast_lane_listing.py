"""Plan 0274 D4: the fast-lane listing names the template test.

Blackbox: runs the harness entry point the Plans workflow runs
(`python3 tests/test_ci_workflow.py --fast-lane-tests`) and reads its output.
"""
import functools
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE_TEST = "tests/test_fleet_plan.py::test_verbatim_template_copy_is_refused"
ZONE_TEST = ("tests/test_orchestrator_session.py::"
             "test_the_zone_rule_matches_the_documented_rule")


@functools.lru_cache(maxsize=1)
def _listing():
    run = subprocess.run(
        [sys.executable, "tests/test_ci_workflow.py", "--fast-lane-tests"],
        cwd=ROOT, capture_output=True, text=True, timeout=300)
    assert run.returncode == 0, run.stderr
    lines = tuple(line.strip() for line in run.stdout.splitlines() if line.strip())
    assert lines, "the fast-lane listing is empty"
    return lines


def _listed(node_id):
    # The listing's entries are handed straight to pytest; a whole file also
    # runs the node, so either form counts as listed.
    path = node_id.split("::", 1)[0]
    return node_id in _listing() or path in _listing()


def test_listing_names_the_template_test():
    assert _listed(TEMPLATE_TEST), _listing()


def test_listing_keeps_the_zone_rule_test():
    assert _listed(ZONE_TEST), _listing()


def test_every_listed_entry_names_an_existing_test_file():
    for entry in _listing():
        path = entry.split("::", 1)[0]
        assert (ROOT / path).is_file(), entry

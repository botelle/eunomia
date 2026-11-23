from __future__ import annotations

import pytest
import ast
import os
from pathlib import Path
import subprocess
import sys


sys.path.insert(0, str(Path(__file__).resolve().parent))
from declared_text import declared_text as read_declared_text  # noqa: E402  (tests/lane/declared_text.py)

REPO_ROOT = Path(__file__).resolve().parents[2]

PLAN_PATH = REPO_ROOT / "plans" / "0191-spec-and-regression-agree-before-merge.md"

CLAIMED_PATHS = [
    "bin/fleet-lane",
    "bin/fleet-meet",
    "bin/fleet-triage",
    "bin/orchestrator",
    "tests/test_fleet_lane.py",
    "tests/test_fleet_meet.py",
    "tests/test_fleet_triage.py",
    "tests/test_spec_regression_gate.py",
    "docs/spec-regression-flow.md",
    "plans/0191-spec-and-regression-agree-before-merge.md",
]

CLAIMED_BINARIES = [
    "bin/fleet-lane",
    "bin/fleet-meet",
    "bin/fleet-triage",
    "bin/orchestrator",
]

ARGPARSE_CLIS = [
    "bin/fleet-lane",
    "bin/fleet-meet",
    "bin/fleet-triage",
    "bin/fleet-bundle",
    "bin/fleet-models",
    "bin/fleet-db-migrate",
]

REQUIRED_SECTIONS = [
    "## 1. Goal",
    "## 2. Deliverables",
    "## 3. Boundaries",
    "## 4. Definition of done",
    "## 5. Handoff",
    "## 6. Resources",
]


def _run(argv: list[str], env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        argv,
        cwd=str(REPO_ROOT),
        env=env,
        text=True,
        capture_output=True,
        timeout=120,
        check=False,
    )


@pytest.mark.skip(reason="asserts on the private fleet's plan history, which the public cut omits")
def test_plan_0191_lint_and_sections() -> None:
    assert PLAN_PATH.is_file(), f"Missing plan file: {PLAN_PATH}"
    plan_text = PLAN_PATH.read_text(encoding="utf-8")
    for section in REQUIRED_SECTIONS:
        assert section in plan_text, f"Plan 0191 missing required section {section!r}"
    assert "id: 0191-spec-and-regression-agree-before-merge" in plan_text
    assert "repo: operator/eunomia" in plan_text
    assert "zone: public" in plan_text

    proc = _run([sys.executable, str(REPO_ROOT / "bin/fleet-plan"), "lint", str(PLAN_PATH)])
    assert proc.returncode == 0, (
        f"fleet-plan lint failed (rc={proc.returncode}):\nstdout={proc.stdout}\nstderr={proc.stderr}"
    )


@pytest.mark.skip(reason="asserts on the private fleet's plan history, which the public cut omits")
def test_plan_0191_claimed_paths_exist_and_binaries_parse() -> None:
    for rel_path in CLAIMED_PATHS:
        full_path = REPO_ROOT / rel_path
        assert full_path.is_file(), f"Claimed path from plan 0191 does not exist: {rel_path}"

    for rel_bin in CLAIMED_BINARIES:
        bin_path = REPO_ROOT / rel_bin
        assert os.access(bin_path, os.X_OK), f"Executable bit not set on {rel_bin}"
        source = bin_path.read_text(encoding="utf-8")
        ast.parse(source, filename=rel_bin)


def test_argparse_clis_help_and_malformed_flag_exit_codes() -> None:
    for rel_cli in ARGPARSE_CLIS:
        cli_path = str(REPO_ROOT / rel_cli)
        help_proc = _run([sys.executable, cli_path, "--help"])
        assert help_proc.returncode == 0, (
            f"{rel_cli} --help exited {help_proc.returncode}: {help_proc.stderr}"
        )
        assert "usage:" in help_proc.stdout.lower(), (
            f"{rel_cli} --help did not print usage to stdout: {help_proc.stdout!r}"
        )

        bad_proc = _run([sys.executable, cli_path, "--definitely-unknown-flag-0191"])
        assert bad_proc.returncode == 2, (
            f"{rel_cli} with unknown flag expected exit 2, got {bad_proc.returncode}"
        )
        assert bad_proc.stderr.strip() != "", (
            f"{rel_cli} with unknown flag wrote no diagnostics to stderr"
        )


def test_declared_behaviour_and_flow_spec_updated() -> None:
    # Either layout: one file, or docs/declared-behaviour/ (plan 0221). The
    # helper raises when neither exists, which is what the claimed-path check
    # asserted before.
    declared_text = read_declared_text(REPO_ROOT)
    assert "# eunomia — declared behaviour" in declared_text
    for prog in CLAIMED_BINARIES:
        heading = f"### {prog}"
        assert heading in declared_text, (
            f"the declared-behaviour document is missing section {heading!r}"
        )

    flow_path = REPO_ROOT / "docs/spec-regression-flow.md"
    flow_text = flow_path.read_text(encoding="utf-8")
    assert len(flow_text.strip()) > 0, "docs/spec-regression-flow.md must not be empty"
    lower_flow = flow_text.lower()
    assert "mediator" in lower_flow, "docs/spec-regression-flow.md must document the Mediator role"
    assert "sha" in lower_flow, "docs/spec-regression-flow.md must document exact SHA matching"
    assert "merge" in lower_flow, "docs/spec-regression-flow.md must document the pre-merge checklist/procedure"


def test_db_migrate_dry_run_does_not_create_db(tmp_path: Path) -> None:
    db_file = tmp_path / "nonexistent-fleet.db"
    env = os.environ.copy()
    env["FLEET_DB"] = str(db_file)
    proc = _run([sys.executable, str(REPO_ROOT / "bin/fleet-db-migrate"), "--dry-run"], env=env)
    assert proc.returncode == 0, (
        f"fleet-db-migrate --dry-run failed (rc={proc.returncode}): {proc.stderr}"
    )
    assert "ok " in proc.stdout
    assert not db_file.exists(), "fleet-db-migrate --dry-run must not create the database file"


def test_declared_behaviour_and_spec_regression_gate_suites() -> None:
    for rel_test in ("tests/test_declared_behaviour.py", "tests/test_spec_regression_gate.py"):
        test_path = REPO_ROOT / rel_test
        assert test_path.is_file(), f"Expected test suite {rel_test} to exist"
        proc = _run([sys.executable, "-m", "pytest", "-q", "-rs", str(test_path)])
        assert proc.returncode == 0, (
            f"pytest {rel_test} failed (rc={proc.returncode}):\nstdout={proc.stdout}\nstderr={proc.stderr}"
        )

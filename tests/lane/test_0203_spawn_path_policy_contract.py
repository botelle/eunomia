from __future__ import annotations

import ast
import json
import os
from pathlib import Path
import subprocess
import sys
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PLAN_REL = "plans/0203-a-change-deny-judges-a-plan-by-its-declared-paths.md"


@pytest.mark.covers("D1", "D2")
@pytest.mark.skip(reason="asserts on the private fleet's plan history, which the public cut omits")
def test_plan_0203_lint_passes() -> None:
    plan_path = REPO_ROOT / PLAN_REL
    assert plan_path.is_file(), f"missing plan file: {plan_path}"

    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "bin/fleet-plan"), "lint", str(plan_path)],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, (
        f"fleet-plan lint failed (rc={proc.returncode}):\n"
        f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
    )


@pytest.mark.covers("D1", "D2")
def test_spawn_path_policy_suite_passes(tmp_path: Path) -> None:
    suite_path = REPO_ROOT / "tests/test_spawn_path_policy.py"
    assert suite_path.is_file(), f"missing deliverable test file: {suite_path}"

    env = os.environ.copy()
    scratch_tmp = tmp_path / "tmp"
    scratch_tmp.mkdir(parents=True, exist_ok=True)
    env["TMPDIR"] = str(scratch_tmp)

    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:randomly",
            str(suite_path),
        ],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, (
        f"pytest {suite_path} failed (rc={proc.returncode}):\n"
        f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
    )


@pytest.mark.covers("D1", "D2")
def test_spawn_path_policy_suite_covers_declared_surfaces() -> None:
    suite_path = REPO_ROOT / "tests/test_spawn_path_policy.py"
    assert suite_path.is_file(), f"missing deliverable test file: {suite_path}"

    source = suite_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(suite_path))
    test_funcs = [
        node.name
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name.startswith("test_")
    ]
    assert len(test_funcs) >= 5, (
        f"expected multiple test functions in {suite_path}, found: {test_funcs}"
    )

    for identifier in (
        "denied_paths",
        "check_policy",
        "EUNOMIA_IMPL_RUNNER",
        "parse_list_field",
        "_parse_list_field",
    ):
        assert identifier in source, (
            f"expected {suite_path} to exercise {identifier!r} per Plan 0203 D1/D2"
        )


@pytest.mark.covers("D2")
def test_model_policy_doc_describes_spawn_paths_and_read_deny() -> None:
    doc_path = REPO_ROOT / "docs/model-policy.md"
    assert doc_path.is_file(), f"missing documentation file: {doc_path}"

    text = doc_path.read_text(encoding="utf-8").lower()
    assert len(text.strip()) > 0, "docs/model-policy.md must not be empty"
    for required_term in ("implementer", "read", "change", "paths"):
        assert required_term in text, (
            f"docs/model-policy.md missing expected term {required_term!r}"
        )


@pytest.mark.covers("D1", "D2")
def test_declared_behaviour_orchestrator_and_bundle_contract() -> None:
    orch_doc = REPO_ROOT / "docs/declared-behaviour/orchestrator.md"
    mono_doc = REPO_ROOT / "docs/declared-behaviour.md"
    assert orch_doc.is_file() or mono_doc.is_file(), (
        "expected docs/declared-behaviour/orchestrator.md or docs/declared-behaviour.md"
    )

    if orch_doc.is_file():
        orch_text = orch_doc.read_text(encoding="utf-8")
        assert "### bin/orchestrator" in orch_text

    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "bin/fleet-bundle"), str(REPO_ROOT)],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, (
        f"fleet-bundle failed (rc={proc.returncode}):\n"
        f"stderr:\n{proc.stderr}"
    )
    bundle = json.loads(proc.stdout)
    declared_behaviour = bundle.get("declared_behaviour")
    assert isinstance(declared_behaviour, str) and "### bin/orchestrator" in declared_behaviour

    gaps = bundle.get("gaps", [])
    doc_gaps = [
        g for g in gaps if isinstance(g, dict) and g.get("target") == "docs/declared-behaviour.md"
    ]
    assert doc_gaps == [], f"unexpected declared-behaviour gaps: {doc_gaps}"

    orch_section = declared_behaviour.split("### bin/orchestrator", 1)[1]
    next_heading = orch_section.find("\n### ")
    if next_heading != -1:
        orch_section = orch_section[:next_heading]
    lower_section = orch_section.lower()
    assert "policy" in lower_section or "deny" in lower_section or "denied" in lower_section, (
        "expected bin/orchestrator declared-behaviour section to document the policy refusals"
    )


@pytest.mark.covers("D1")
def test_orchestrator_cli_usage_and_missing_session_refusals(tmp_path: Path) -> None:
    orchestrator_bin = REPO_ROOT / "bin/orchestrator"
    assert orchestrator_bin.is_file(), f"missing executable: {orchestrator_bin}"

    env = os.environ.copy()
    env.pop("EUNOMIA_SESSION", None)
    env["EUNOMIA_FLEET_DIR"] = str(tmp_path / "fleet")
    env["TMPDIR"] = str(tmp_path)

    proc_no_args = subprocess.run(
        [sys.executable, str(orchestrator_bin)],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc_no_args.returncode == 2, (
        f"expected exit 2 on wrong positional args, got {proc_no_args.returncode}"
    )
    assert proc_no_args.stdout == "", "bin/orchestrator must never write to stdout"
    assert proc_no_args.stderr.strip() != "", "expected diagnostic on stderr"

    proc_no_session = subprocess.run(
        [
            sys.executable,
            str(orchestrator_bin),
            "operator/eunomia",
            PLAN_REL,
            "lease-0203-check",
        ],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc_no_session.returncode == 2, (
        f"expected exit 2 when EUNOMIA_SESSION is unset, got {proc_no_session.returncode}"
    )
    assert proc_no_session.stdout == "", "bin/orchestrator must never write to stdout"
    assert proc_no_session.stderr.strip() != "", "expected diagnostic on stderr"

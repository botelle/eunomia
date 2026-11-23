from __future__ import annotations

import pytest
import ast
import json
import os
import plistlib
import subprocess
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from declared_text import declared_text as read_declared_text  # noqa: E402  (tests/lane/declared_text.py)

REPO_ROOT = Path(__file__).resolve().parents[2]
DEPSD_BIN = REPO_ROOT / "bin" / "fleet-depsd"
PLAN_REVIEW_BIN = REPO_ROOT / "bin" / "fleet-plan-review"
DB_MIGRATE_BIN = REPO_ROOT / "bin" / "fleet-db-migrate"
PLAN_BIN = REPO_ROOT / "bin" / "fleet-plan"
BUNDLE_BIN = REPO_ROOT / "bin" / "fleet-bundle"


def _run(
    argv: list[str],
    *,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    run_env = os.environ.copy()
    if env is not None:
        run_env.update(env)
    return subprocess.run(
        argv,
        cwd=REPO_ROOT,
        env=run_env,
        text=True,
        capture_output=True,
        timeout=30,
        check=False,
    )


def _fresh_db(tmp_path: Path) -> Path:
    db_path = tmp_path / "fleet.db"
    res = _run([sys.executable, str(DB_MIGRATE_BIN)], env={"FLEET_DB": str(db_path)})
    assert res.returncode == 0, f"fleet-db-migrate failed: {res.stderr}"
    assert db_path.is_file(), "fleet-db-migrate did not create FLEET_DB file"
    return db_path


def test_executables_exist_and_have_exec_mode() -> None:
    for path in (DEPSD_BIN, PLAN_REVIEW_BIN, DB_MIGRATE_BIN, PLAN_BIN, BUNDLE_BIN):
        assert path.is_file(), f"missing executable: {path}"
        assert os.access(path, os.X_OK), f"not executable: {path}"


def test_fleet_depsd_cli_surface() -> None:
    top_help = _run([sys.executable, str(DEPSD_BIN), "--help"])
    assert top_help.returncode == 0, top_help.stderr
    assert "attestations" in top_help.stdout
    assert "serve" in top_help.stdout

    attest_help = _run([sys.executable, str(DEPSD_BIN), "attestations", "--help"])
    assert attest_help.returncode == 0, attest_help.stderr
    assert "--json" in attest_help.stdout
    assert "--db" in attest_help.stdout

    serve_help = _run([sys.executable, str(DEPSD_BIN), "serve", "--help"])
    assert serve_help.returncode == 0, serve_help.stderr
    for flag in ("--once", "--dry-run", "--db"):
        assert flag in serve_help.stdout, f"missing flag {flag} in fleet-depsd serve --help"

    bad_flag = _run([sys.executable, str(DEPSD_BIN), "serve", "--no-such-flag"])
    assert bad_flag.returncode != 0


def test_fleet_plan_review_cli_surface() -> None:
    top_help = _run([sys.executable, str(PLAN_REVIEW_BIN), "--help"])
    assert top_help.returncode == 0, top_help.stderr
    for subcmd in ("enqueue", "status", "worker"):
        assert subcmd in top_help.stdout, f"missing subcommand {subcmd}"

    enqueue_help = _run([sys.executable, str(PLAN_REVIEW_BIN), "enqueue", "--help"])
    assert enqueue_help.returncode == 0, enqueue_help.stderr
    assert "repo" in enqueue_help.stdout
    assert "pr" in enqueue_help.stdout
    assert "--db" in enqueue_help.stdout

    status_help = _run([sys.executable, str(PLAN_REVIEW_BIN), "status", "--help"])
    assert status_help.returncode == 0, status_help.stderr
    for flag in ("--repo", "--pr", "--json", "--db"):
        assert flag in status_help.stdout, f"missing flag {flag} in fleet-plan-review status --help"

    worker_help = _run([sys.executable, str(PLAN_REVIEW_BIN), "worker", "--help"])
    assert worker_help.returncode == 0, worker_help.stderr
    for flag in ("--limit", "--claim-ttl", "--db"):
        assert flag in worker_help.stdout, f"missing flag {flag} in fleet-plan-review worker --help"


def test_fleet_plan_review_argument_type_validation() -> None:
    bad_enqueue_pr = _run(
        [sys.executable, str(PLAN_REVIEW_BIN), "enqueue", "operator/eunomia", "not-an-int"]
    )
    assert bad_enqueue_pr.returncode != 0

    bad_status_pr = _run(
        [sys.executable, str(PLAN_REVIEW_BIN), "status", "--pr", "not-an-int"]
    )
    assert bad_status_pr.returncode != 0

    bad_worker_limit = _run(
        [sys.executable, str(PLAN_REVIEW_BIN), "worker", "--limit", "not-an-int"]
    )
    assert bad_worker_limit.returncode != 0

    bad_worker_ttl = _run(
        [sys.executable, str(PLAN_REVIEW_BIN), "worker", "--claim-ttl", "not-a-float"]
    )
    assert bad_worker_ttl.returncode != 0


def test_fresh_db_status_and_attestations_json(tmp_path: Path) -> None:
    db_path = _fresh_db(tmp_path)

    status_res = _run(
        [sys.executable, str(PLAN_REVIEW_BIN), "status", "--db", str(db_path), "--json"],
        env={"FLEET_DB": str(db_path)},
    )
    assert status_res.returncode == 0, status_res.stderr
    status_payload: Any = json.loads(status_res.stdout)
    assert isinstance(status_payload, (list, dict))

    attest_res = _run(
        [sys.executable, str(DEPSD_BIN), "attestations", "--db", str(db_path), "--json"],
        env={"FLEET_DB": str(db_path)},
    )
    assert attest_res.returncode == 0, attest_res.stderr
    attest_payload: Any = json.loads(attest_res.stdout)
    assert isinstance(attest_payload, (list, dict))


def test_bundle_contract_preserves_depsd_and_plan_review_surface() -> None:
    res = _run([sys.executable, str(BUNDLE_BIN), "--format", "json"])
    assert res.returncode == 0, res.stderr
    bundle: Any = json.loads(res.stdout)
    assert isinstance(bundle, dict)

    clis_raw = bundle.get("clis", [])
    assert isinstance(clis_raw, list)
    clis_by_path: dict[str, dict[str, Any]] = {
        entry["path"]: entry
        for entry in clis_raw
        if isinstance(entry, dict) and isinstance(entry.get("path"), str)
    }
    assert "bin/fleet-depsd" in clis_by_path
    assert "bin/fleet-plan-review" in clis_by_path

    depsd_sub = clis_by_path["bin/fleet-depsd"].get("subcommands", {})
    assert isinstance(depsd_sub, dict)
    assert "attestations" in depsd_sub
    assert "serve" in depsd_sub

    pr_sub = clis_by_path["bin/fleet-plan-review"].get("subcommands", {})
    assert isinstance(pr_sub, dict)
    for name in ("enqueue", "status", "worker"):
        assert name in pr_sub

    config_raw = bundle.get("config_keys", [])
    assert isinstance(config_raw, list)
    config_by_name: dict[str, list[str]] = {
        entry["name"]: entry["read_by"]
        for entry in config_raw
        if isinstance(entry, dict)
        and isinstance(entry.get("name"), str)
        and isinstance(entry.get("read_by"), list)
    }
    for env_key in (
        "EUNOMIA_SESSION",
        "FLEET_DB",
        "FLEET_DEPSD_ATTEST_TOKEN_CMD",
        "FLEET_DEPSD_BIND",
        "FLEET_DEPSD_POLL",
        "FLEET_DEPSD_WEBHOOK_SECRET_CMD",
    ):
        assert env_key in config_by_name, f"missing config key {env_key}"
        assert "bin/fleet-depsd" in config_by_name[env_key], (
            f"bin/fleet-depsd must read {env_key}"
        )

    for env_key in ("EUNOMIA_SESSION", "FLEET_DB"):
        assert "bin/fleet-plan-review" in config_by_name[env_key], (
            f"bin/fleet-plan-review must read {env_key}"
        )

    vocabs_raw = bundle.get("vocabularies", [])
    assert isinstance(vocabs_raw, list)
    enforcing_sets = [
        entry.get("values", [])
        for entry in vocabs_raw
        if isinstance(entry, dict)
        and entry.get("name") == "ENFORCING"
        and entry.get("source") in ("bin/fleet-attest", "bin/fleet-merge")
    ]
    assert len(enforcing_sets) == 2
    for values in enforcing_sets:
        assert isinstance(values, list)
        assert "bin/fleet-depsd" in values
        assert "launchd/org.eunomia.fleet-depsd.plist" in values


@pytest.mark.skip(reason="asserts on the private fleet's plan history, which the public cut omits")
def test_plan_0189_claimed_paths_and_documents() -> None:
    plan_path = REPO_ROOT / "plans" / "0189-forgejo-queues-plan-reviews.md"
    assert plan_path.is_file()

    lint_res = _run([sys.executable, str(PLAN_BIN), "lint", str(plan_path)])
    assert lint_res.returncode == 0, lint_res.stderr

    plist_path = REPO_ROOT / "launchd" / "org.eunomia.fleet-depsd.plist"
    assert plist_path.is_file()
    plist_data = plistlib.loads(plist_path.read_bytes())
    assert isinstance(plist_data, dict)
    assert plist_data.get("Label") == "org.eunomia.fleet-depsd"

    webhook_test_path = REPO_ROOT / "tests" / "test_plan_review_webhook.py"
    assert webhook_test_path.is_file(), (
        "plans/0189 claims tests/test_plan_review_webhook.py as a deliverable path"
    )
    ast.parse(webhook_test_path.read_text(encoding="utf-8"))

    dispatch_doc = REPO_ROOT / "docs" / "plan-review-dispatch.md"
    assert dispatch_doc.is_file(), (
        "plans/0189 requires docs/plan-review-dispatch.md describing delivery-to-review flow"
    )
    dispatch_text = dispatch_doc.read_text(encoding="utf-8")
    assert len(dispatch_text.strip()) > 0
    assert "/webhook/forgejo" in dispatch_text or "webhook" in dispatch_text.lower()

    depsd_doc = REPO_ROOT / "docs" / "depsd.md"
    assert depsd_doc.is_file()
    assert len(depsd_doc.read_text(encoding="utf-8").strip()) > 0

    # Either layout: one file, or docs/declared-behaviour/ (plan 0221).
    declared_text = read_declared_text(REPO_ROOT)
    assert "bin/fleet-depsd" in declared_text
    assert "/webhook/forgejo" in declared_text

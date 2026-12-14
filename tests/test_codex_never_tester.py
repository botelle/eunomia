"""A Codex runner can never serve `tester` (plan 0240).

`validate_runner` refuses it by harness, not by name, so a new Codex model
needs no edit here to stay refused.
"""
import importlib.machinery
import importlib.util
import types
from pathlib import Path

import pytest

BIN = Path(__file__).resolve().parent.parent / "bin"


def _load(name, mod_name=None):
    mod_name = mod_name or name.replace("-", "_")
    loader = importlib.machinery.SourceFileLoader(mod_name, str(BIN / name))
    spec = importlib.util.spec_from_loader(mod_name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


@pytest.fixture
def fm(tmp_path, monkeypatch):
    monkeypatch.setenv("FLEET_DB", str(tmp_path / "fleet.db"))
    return _load("fleet-models")


@pytest.mark.parametrize("runner", ["sub-codex", "sub-codex-sol",
                                     "sub-codex-terra", "sub-codex-luna",
                                     "sub-codex-astra"])
def test_every_codex_runner_is_refused_at_tester(fm, runner):
    con = fm.connect()
    with pytest.raises(fm.ReviewerRunnerRefused) as e:
        fm.set_runner(con, "operator/eunomia", "tester", runner)
    assert runner in str(e.value)
    assert con.execute("SELECT COUNT(*) FROM repo_model").fetchone()[0] == 0


def test_antigravity_still_succeeds_at_tester(fm):
    con = fm.connect()
    ordinal, changed = fm.set_runner(con, "operator/eunomia", "tester", "sub-antigravity")
    assert changed and ordinal == 1


def test_a_tester_row_holding_codex_is_refused_at_resolve(fm):
    con = fm.connect()
    con.execute(
        "INSERT INTO repo_model (repo, position, ordinal, runner, disabled) "
        "VALUES ('operator/eunomia', 'tester', 1, 'sub-codex', 0)")
    con.commit()
    with pytest.raises(fm.ReviewerRunnerRefused):
        fm.resolve(con, "operator/eunomia", "tester")


def test_code_reviewer_still_accepts_codex(fm):
    con = fm.connect()
    ordinal, changed = fm.set_runner(con, "operator/eunomia", "code_reviewer", "sub-codex")
    assert changed and ordinal == 1


def test_a_new_runner_name_is_refused_at_tester_by_its_harness(fm, monkeypatch):
    orch = fm._load_orchestrator()
    stub = orch.Runner("stub-codex-nova", (orch.CODEX_BIN,), False, "local_cli", (), "",
                       "x", provenance="us-hosted", model="gpt-9-nova")
    stub_runners = dict(orch.RUNNERS)
    stub_runners["stub-codex-nova"] = stub
    monkeypatch.setattr(fm, "_load_orchestrator", lambda: types.SimpleNamespace(
        RUNNERS=stub_runners, Runner=orch.Runner, EPEIUS_BIN=orch.EPEIUS_BIN,
        ANTIGRAVITY_BIN=orch.ANTIGRAVITY_BIN, CODEX_BIN=orch.CODEX_BIN,
        PROVENANCE_CLASSES=orch.PROVENANCE_CLASSES))
    assert fm.runner_harness(stub) == "codex"
    with pytest.raises(fm.ReviewerRunnerRefused):
        fm.validate_runner("stub-codex-nova", "tester")

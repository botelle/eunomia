"""Tests for `fleet-models choices` (plan 0247 D1/D2): a seat offers only the
runners its type can start and the current policy allows.
"""
import hashlib
import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
BIN = ROOT / "bin"


def _load(name, mod_name=None):
    mod_name = mod_name or name.replace("-", "_")
    loader = importlib.machinery.SourceFileLoader(mod_name, str(BIN / name))
    spec = importlib.util.spec_from_loader(mod_name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def _fm(tmp_path, monkeypatch, db_name="fleet.db"):
    monkeypatch.setenv("FLEET_DB", str(tmp_path / db_name))
    return _load("fleet-models")


def _write_policy(tmp_path, policy):
    path = tmp_path / "candidate-policy.json"
    path.write_text(json.dumps(policy))
    return path


# ------------------------------------------------------------------------- D1


def test_seat_type_covers_every_position_and_groups_match_the_plan(tmp_path, monkeypatch):
    mod = _fm(tmp_path, monkeypatch)
    assert set(mod.SEAT_TYPE) == set(mod.POSITIONS)
    by_type = {}
    for position, t in mod.SEAT_TYPE.items():
        by_type.setdefault(t, set()).add(position)
    assert by_type["write"] == {"implementer"}
    assert by_type["docs"] == {"tester"}
    assert by_type["read"] == {"plan_reviewer", "code_reviewer", "style_reviewer",
                               "lane_reviewer", "mediator", "followup_triage"}
    assert by_type[None] == {"impl_supervisor", "test_supervisor"}


def test_seat_default_tier_is_complex_only_at_ordinal_one_of_the_paired_reviewers(
        tmp_path, monkeypatch):
    mod = _fm(tmp_path, monkeypatch)
    assert mod.seat_default_tier("plan_reviewer", 1) == "complex"
    assert mod.seat_default_tier("code_reviewer", 1) == "complex"
    assert mod.seat_default_tier("plan_reviewer", 2) == "general"
    assert mod.seat_default_tier("implementer") == "focused"
    assert mod.seat_default_tier("tester") == "general"


# ------------------------------------------------------------------------- D2


def test_choices_at_tester_offers_exactly_the_lane_adapter_table(tmp_path, monkeypatch):
    mod = _fm(tmp_path, monkeypatch)
    con = mod.connect()
    result = mod.choices(con, "operator/eunomia", "tester")
    orch = mod._load_orchestrator()
    lane = mod._load_lane()
    adapters = set(lane.build_adapters(orch))
    # The adapter table alone is not the whole "startable" answer at
    # `tester`: `validate_runner` still refuses a Codex or muse runner
    # there (plan 0240; no muse tester spawn path yet) even though each has
    # its own adapter table entry.
    startable = set()
    for name in adapters & set(orch.RUNNERS):
        try:
            mod.validate_runner(name, "tester")
        except mod.ReviewerRunnerRefused:
            continue
        startable.add(name)
    offered = {r["runner"] for r in result["runners"] if r["offered"]}
    assert offered == startable
    for row in result["runners"]:
        if row["runner"] not in startable:
            assert row["reason"]["kind"] == "type"


def test_choices_at_tester_refuses_codex_and_muse_despite_their_adapter_entries(
        tmp_path, monkeypatch):
    """`startable`'s own boundary — one function, no table of its own — asks
    both bin/fleet-lane's adapter table AND `validate_runner`; a runner the
    adapter table alone would offer but `set`/`resolve` still refuse must
    report `type`, not `offered` (review of eunomia#1716)."""
    mod = _fm(tmp_path, monkeypatch)
    con = mod.connect()
    orch = mod._load_orchestrator()
    lane = mod._load_lane()
    adapters = set(lane.build_adapters(orch))
    result = mod.choices(con, "operator/eunomia", "tester")
    by_name = {r["runner"]: r for r in result["runners"]}
    for name in ("sub-codex", "sub-muse"):
        assert name in adapters, (
            f"{name} must stay in bin/fleet-lane's adapter table for this "
            "test to mean anything")
        row = by_name[name]
        assert row["offered"] is False
        assert row["reason"]["kind"] == "type"


def test_choices_at_tester_grows_with_a_stub_adapter(tmp_path, monkeypatch):
    mod = _fm(tmp_path, monkeypatch)
    con = mod.connect()
    orch = mod._load_orchestrator()
    real_lane = mod._load_lane()
    real_adapters = real_lane.build_adapters(orch)

    stub_name = sorted(orch.RUNNERS)[0]
    for name in sorted(orch.RUNNERS):
        if name not in real_adapters:
            stub_name = name
            break
    assert stub_name not in real_adapters, "need a runner the real table lacks"

    before = mod.choices(con, "operator/eunomia", "tester")
    before_offered = {r["runner"] for r in before["runners"] if r["offered"]}
    assert stub_name not in before_offered

    class FakeLane:
        @staticmethod
        def build_adapters(orch_mod):
            out = dict(real_lane.build_adapters(orch_mod))
            out[stub_name] = {}
            return out

    monkeypatch.setattr(mod, "_load_lane", lambda: FakeLane())
    after = mod.choices(con, "operator/eunomia", "tester")
    after_offered = {r["runner"] for r in after["runners"] if r["offered"]}
    assert after_offered == before_offered | {stub_name}


def test_choices_at_mediator_offers_exactly_fleet_triage_adapters(tmp_path, monkeypatch):
    mod = _fm(tmp_path, monkeypatch)
    con = mod.connect()
    orch = mod._load_orchestrator()
    triage = mod._load_triage()
    result = mod.choices(con, "operator/eunomia", "mediator")
    offered = {r["runner"] for r in result["runners"] if r["offered"]}
    assert offered == set(triage.ADAPTERS) & set(orch.RUNNERS)


def test_reviewer_position_reports_validate_runner_refusal_as_type(tmp_path, monkeypatch):
    mod = _fm(tmp_path, monkeypatch)
    con = mod.connect()
    orch = mod._load_orchestrator()
    refused = None
    for name in sorted(orch.RUNNERS):
        try:
            mod.validate_runner(name, "plan_reviewer")
        except mod.ReviewerRunnerRefused as e:
            refused = (name, str(e))
            break
    assert refused, "need at least one runner validate_runner refuses at plan_reviewer"
    name, text = refused
    result = mod.choices(con, "operator/eunomia", "plan_reviewer")
    row = next(r for r in result["runners"] if r["runner"] == name)
    assert row["offered"] is False
    assert row["reason"] == {"kind": "type", "text": text}


def test_policy_override_denies_one_repo_and_leaves_another_alone(tmp_path, monkeypatch):
    mod = _fm(tmp_path, monkeypatch)
    con = mod.connect()
    policy = {"v": 1,
              "model_groups": {"G": {"runners": ["sub-opus-5-5"]}},
              "repo_groups": {"A": {"repos": ["operator/eunomia"]}},
              "deny": [{"models": "G", "repos": "A", "positions": ["*"],
                       "why": "test"}]}
    candidate = _write_policy(tmp_path, policy)

    denied = mod.choices(con, "operator/eunomia", "plan_reviewer",
                         policy_path=candidate)
    row = next(r for r in denied["runners"] if r["runner"] == "sub-opus-5-5")
    assert row["offered"] is False
    assert row["reason"]["kind"] == "policy"

    allowed = mod.choices(con, "operator/ares", "plan_reviewer", policy_path=candidate)
    row = next(r for r in allowed["runners"] if r["runner"] == "sub-opus-5-5")
    assert row["offered"] is True
    assert "reason" not in row


def test_a_runner_both_unstartable_and_denied_reports_type(tmp_path, monkeypatch):
    mod = _fm(tmp_path, monkeypatch)
    con = mod.connect()
    orch = mod._load_orchestrator()
    lane = mod._load_lane()
    adapters = set(lane.build_adapters(orch))
    unstartable = next(n for n in sorted(orch.RUNNERS) if n not in adapters)
    policy = {"v": 1,
              "model_groups": {"G": {"runners": [unstartable]}},
              "repo_groups": {"A": {"repos": ["operator/eunomia"]}},
              "deny": [{"models": "G", "repos": "A", "positions": ["*"],
                       "why": "test"}]}
    candidate = _write_policy(tmp_path, policy)
    result = mod.choices(con, "operator/eunomia", "tester", policy_path=candidate)
    row = next(r for r in result["runners"] if r["runner"] == unstartable)
    assert row["offered"] is False
    assert row["reason"]["kind"] == "type"


def test_default_list_holds_only_offered_runners_of_the_default_tier(tmp_path, monkeypatch):
    mod = _fm(tmp_path, monkeypatch)
    con = mod.connect()
    result = mod.choices(con, "operator/eunomia", "implementer")
    assert result["default_tier"] == "focused"
    offered = {r["runner"] for r in result["runners"] if r["offered"]}
    for name in result["default"]:
        assert name in offered
        assert mod.tier_of_runner(mod._load_orchestrator().RUNNERS[name]) == "focused"


def test_a_seat_set_outside_its_default_tier_is_offered_and_unremarked(tmp_path, monkeypatch):
    mod = _fm(tmp_path, monkeypatch)
    con = mod.connect()
    mod.set_runner(con, "operator/eunomia", "implementer", "sub-opus-5-5", actor="t")
    result = mod.choices(con, "operator/eunomia", "implementer")
    assert result["stored"] == "sub-opus-5-5"
    row = next(r for r in result["runners"] if r["runner"] == "sub-opus-5-5")
    assert row["offered"] is True
    assert "reason" not in row
    assert mod.tier_of_runner(mod._load_orchestrator().RUNNERS["sub-opus-5-5"]) != \
        result["default_tier"]
    assert "sub-opus-5-5" not in result["default"]


def test_choices_writes_no_row_and_no_event_and_exits_0(tmp_path, monkeypatch):
    mod = _fm(tmp_path, monkeypatch)
    con = mod.connect()
    before_rows = con.execute("SELECT COUNT(*) FROM repo_model").fetchone()[0]
    before_changes = con.execute("SELECT COUNT(*) FROM repo_model_change").fetchone()[0]
    for position in mod.POSITIONS:
        mod.choices(con, "operator/eunomia", position)
    after_rows = con.execute("SELECT COUNT(*) FROM repo_model").fetchone()[0]
    after_changes = con.execute("SELECT COUNT(*) FROM repo_model_change").fetchone()[0]
    assert (before_rows, before_changes) == (after_rows, after_changes)
    con.close()

    env = dict(os.environ)
    rc = subprocess.run([sys.executable, "-I", str(BIN / "fleet-models"),
                         "choices", "operator/eunomia", "impl_supervisor", "--json"],
                        env=env, capture_output=True, text=True)
    assert rc.returncode == 0, rc.stderr


def test_cli_choices_catalog_defect_exits_2_not_1(tmp_path):
    """`choices` reads `tiers()` for its `default` list, so a catalog defect
    gets `tiers`'s own exit 2 (docs/declared-behaviour/fleet-models.md) — not
    the exit 1 a plain `UnknownRunner`/malformed-policy-file gets, which is
    what `PolicyRefused` (a `UnknownRunner` subclass) would be caught as if
    the catalog were checked only inside the same `try` as `choices()` itself
    (review of eunomia#1716)."""
    co = tmp_path / "co"
    shutil.copytree(ROOT / "bin", co / "bin", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(ROOT / "config", co / "config")
    bad_catalog = b"{not json"
    (co / "config" / "model-catalog.json").write_bytes(bad_catalog)
    pin = json.dumps({"repo": "operator/modeltiers", "commit": "a" * 40,
                      "sha256": hashlib.sha256(bad_catalog).hexdigest()}).encode()
    (co / "config" / "model-catalog.pin.json").write_bytes(pin)
    env = dict(os.environ, FLEET_DB=str(tmp_path / "fleet.db"))
    rc = subprocess.run([sys.executable, "-I", str(co / "bin" / "fleet-models"),
                         "choices", "operator/eunomia", "implementer"],
                        env=env, capture_output=True, text=True)
    assert rc.returncode == 2, rc.stderr
    assert "not valid JSON" in rc.stderr


# ------------------------------------- set/resolve are unaffected (Boundaries)


def test_set_and_resolve_unaffected_by_a_type_refusal_choices_reports(tmp_path, monkeypatch):
    """A runner `choices` marks not-offered at `tester` for a reason
    `validate_runner` never checked (fleet-lane's adapter table) is still
    accepted by `set`, and still resolves — today's behaviour, untouched."""
    mod = _fm(tmp_path, monkeypatch)
    con = mod.connect()
    orch = mod._load_orchestrator()
    lane = mod._load_lane()
    adapters = set(lane.build_adapters(orch))
    unoffered = next(n for n in sorted(orch.RUNNERS) if n not in adapters)

    choices_before = mod.choices(con, "operator/eunomia", "tester")
    row = next(r for r in choices_before["runners"] if r["runner"] == unoffered)
    assert row["offered"] is False

    ordinal, changed = mod.set_runner(con, "operator/eunomia", "tester",
                                      unoffered, actor="t")
    assert changed
    assert mod.resolve(con, "operator/eunomia", "tester", ordinal) == (unoffered, "repo")


def test_set_and_resolve_unaffected_by_a_policy_refusal_choices_reports(tmp_path, monkeypatch):
    mod = _fm(tmp_path, monkeypatch)
    con = mod.connect()
    ordinal, changed = mod.set_runner(con, "operator/eunomia", "plan_reviewer",
                                      "sub-opus-5-5", actor="t")
    assert changed
    policy = {"v": 1,
              "model_groups": {"G": {"runners": ["sub-opus-5-5"]}},
              "repo_groups": {"A": {"repos": ["operator/eunomia"]}},
              "deny": [{"models": "G", "repos": "A", "positions": ["*"],
                       "why": "test"}]}
    candidate = _write_policy(tmp_path, policy)
    choices_now = mod.choices(con, "operator/eunomia", "plan_reviewer",
                              policy_path=candidate)
    row = next(r for r in choices_now["runners"] if r["runner"] == "sub-opus-5-5")
    assert row["offered"] is False and row["reason"]["kind"] == "policy"
    # `resolve` behaves as before: it is unaffected by a policy file that is
    # never the shipped one, so the stored seat still resolves fine.
    assert mod.resolve(con, "operator/eunomia", "plan_reviewer", ordinal) == \
        ("sub-opus-5-5", "repo")

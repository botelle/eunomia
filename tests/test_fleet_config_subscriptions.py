"""Tests for the subscription-scoped settings in bin/fleet-config (plan 0236
D1): `auto_use_limit_percent`, `expected_windows`, `model_use_limit_percent`
and `reset_schedule`, addressed by `--subscription <label>` beside `--repo`.
Same shape as the repo-scoped settings (plan 0085): one change-log, one
`fleet-setting-changed` event (with `subscription` in its detail), one
ledger rebuild.
"""
import importlib.machinery
import importlib.util
import json
import sqlite3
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


def _fc(tmp_path, monkeypatch, db_name="fleet.db"):
    monkeypatch.setenv("FLEET_DB", str(tmp_path / db_name))
    monkeypatch.setenv("EUNOMIA_FLEET_DIR", str(tmp_path))
    return _load("fleet-config")


def _events(fleet_dir, etype=None):
    p = Path(fleet_dir) / "events.jsonl"
    if not p.exists():
        return []
    evs = [json.loads(l) for l in p.read_text().splitlines() if l.strip()]
    return [e for e in evs if etype is None or e["type"] == etype]


def _collect_events(fdir, monkeypatch):
    collect = _load("fleet-collect")
    monkeypatch.setattr(collect, "DB", fdir / "fleet.db")
    monkeypatch.setattr(collect, "PROJECTS", fdir / "no-projects")
    monkeypatch.setattr(collect, "FLEET_DIR", fdir)
    monkeypatch.setattr(collect, "WORK_ROOT", fdir / "no-work-root")
    collect.main()


def _get(mod, key, subscription, capsys):
    capsys.readouterr()
    rc = mod.main(["get", key, "--subscription", subscription, "--json"])
    out, err = capsys.readouterr()
    return rc, out.strip(), err.strip()


# --------------------------------------------------------------- set/get/unset


def test_set_writes_row_change_and_event(tmp_path, monkeypatch):
    mod = _fc(tmp_path, monkeypatch)
    assert mod.SUBSCRIPTION_EVENT_DETAIL_KEYS == ("key", "subscription", "old", "new")
    con = mod.connect()
    changed, value = mod.set_subscription_value(
        con, "auto_use_limit_percent", "claude", "90", actor="cli:operator")
    assert changed and value == 90

    row = con.execute(
        "SELECT value FROM subscription_setting WHERE subscription='claude' "
        "AND key='auto_use_limit_percent'").fetchone()
    assert row == ("90",)
    changes = con.execute(
        "SELECT old, new, actor FROM subscription_setting_change").fetchall()
    assert changes == [(None, "90", "cli:operator")]

    evs = _events(tmp_path, "fleet-setting-changed")
    assert len(evs) == 1
    assert set(evs[0]["detail"]) == set(mod.SUBSCRIPTION_EVENT_DETAIL_KEYS)
    assert evs[0]["detail"] == {
        "key": "auto_use_limit_percent", "subscription": "claude", "old": None, "new": "90"}


def test_a_set_to_the_value_already_in_force_writes_nothing(tmp_path, monkeypatch):
    mod = _fc(tmp_path, monkeypatch)
    con = mod.connect()
    mod.set_subscription_value(con, "auto_use_limit_percent", "claude", "90", actor="cli:t")
    changed, value = mod.set_subscription_value(
        con, "auto_use_limit_percent", "claude", "90", actor="cli:t")
    assert not changed and value == 90
    assert con.execute(
        "SELECT COUNT(*) FROM subscription_setting_change").fetchone()[0] == 1


def test_unknown_subscription_and_unknown_key_are_refused(tmp_path, monkeypatch):
    mod = _fc(tmp_path, monkeypatch)
    con = mod.connect()
    with pytest.raises(ValueError):
        mod.set_subscription_value(con, "auto_use_limit_percent", "openai", "80")
    with pytest.raises(mod.UnknownSetting):
        mod.set_subscription_value(con, "not_a_key", "claude", "80")
    assert con.execute(
        "SELECT COUNT(*) FROM subscription_setting_change").fetchone()[0] == 0


def test_the_cli_requires_subscription_and_refuses_repo_for_a_subscription_key(
        tmp_path, monkeypatch, capsys):
    mod = _fc(tmp_path, monkeypatch)
    assert mod.main(["get", "auto_use_limit_percent"]) == 1
    assert mod.main(["get", "auto_use_limit_percent", "--repo", "operator/x"]) == 1
    assert mod.main(["get", "review_bar", "--subscription", "claude"]) == 1
    assert mod.main(["get", "dispatch_cap", "--subscription", "claude"]) == 1


def test_unset_returns_to_the_builtin_default(tmp_path, monkeypatch, capsys):
    mod = _fc(tmp_path, monkeypatch)
    assert mod.main(["set", "auto_use_limit_percent", "90", "--subscription", "claude"]) == 0
    capsys.readouterr()
    assert mod.main(["unset", "auto_use_limit_percent", "--subscription", "claude"]) == 0
    rc, out, _err = _get(mod, "auto_use_limit_percent", "claude", capsys)
    d = json.loads(out)
    assert (d["value"], d["source"]) == (80, "builtin")


# ----------------------------------------------------------- expected_windows


def test_expected_windows_default_per_account(tmp_path, monkeypatch, capsys):
    mod = _fc(tmp_path, monkeypatch)
    mod.connect().close()
    rc, out, _err = _get(mod, "expected_windows", "claude", capsys)
    assert json.loads(out)["value"] == "weekly"
    rc, out, _err = _get(mod, "expected_windows", "gemini", capsys)
    assert json.loads(out)["value"] == "session|weekly"


@pytest.mark.parametrize("bad", [
    "", "weekly|weekly", "3p-weekly", "fable", "argon-weekly", "a\nb", 123])
def test_expected_windows_refusals_write_nothing(tmp_path, monkeypatch, bad):
    mod = _fc(tmp_path, monkeypatch)
    con = mod.connect()
    with pytest.raises(ValueError):
        mod.set_subscription_value(con, "expected_windows", "claude", bad)
    assert con.execute(
        "SELECT COUNT(*) FROM subscription_setting").fetchone()[0] == 0


def test_expected_windows_set_get_unset(tmp_path, monkeypatch, capsys):
    mod = _fc(tmp_path, monkeypatch)
    assert mod.main(
        ["set", "expected_windows", "session|weekly", "--subscription", "claude"]) == 0
    capsys.readouterr()
    rc, out, _err = _get(mod, "expected_windows", "claude", capsys)
    assert json.loads(out)["value"] == "session|weekly"
    assert mod.main(["unset", "expected_windows", "--subscription", "claude"]) == 0
    capsys.readouterr()
    rc, out, _err = _get(mod, "expected_windows", "claude", capsys)
    assert json.loads(out)["value"] == "weekly"


# ----------------------------------------------------- auto_use_limit_percent


@pytest.mark.parametrize("bad", ["0", "101", "-1", "abc", "50.5", True])
def test_auto_use_limit_percent_refusals_write_nothing(tmp_path, monkeypatch, bad):
    mod = _fc(tmp_path, monkeypatch)
    con = mod.connect()
    with pytest.raises(ValueError):
        mod.set_subscription_value(con, "auto_use_limit_percent", "claude", bad)
    assert con.execute(
        "SELECT COUNT(*) FROM subscription_setting").fetchone()[0] == 0


def test_auto_use_limit_percent_defaults_to_80(tmp_path, monkeypatch, capsys):
    mod = _fc(tmp_path, monkeypatch)
    mod.connect().close()
    rc, out, _err = _get(mod, "auto_use_limit_percent", "codex", capsys)
    assert json.loads(out)["value"] == 80


# ------------------------------------------------------- model_use_limit_percent


def test_model_use_limit_percent_set_get_unset(tmp_path, monkeypatch, capsys):
    mod = _fc(tmp_path, monkeypatch)
    assert mod.main(
        ["set", "model_use_limit_percent", "fable=50", "--subscription", "claude"]) == 0
    capsys.readouterr()
    rc, out, _err = _get(mod, "model_use_limit_percent", "claude", capsys)
    assert json.loads(out)["value"] == "fable=50"
    assert mod.parse_model_use_limit_percent("fable=50") == {"fable": 50}
    assert mod.main(["unset", "model_use_limit_percent", "--subscription", "claude"]) == 0
    capsys.readouterr()
    rc, out, _err = _get(mod, "model_use_limit_percent", "claude", capsys)
    assert json.loads(out)["value"] == ""


@pytest.mark.parametrize("subscription,bad", [
    ("claude", "weekly=50"),
    ("claude", "fable=0"),
    ("claude", "fable=101"),
    ("claude", "fable=50|fable=60"),
    ("claude", "argon-weekly=50"),
    ("gemini", "fable=50"),
])
def test_model_use_limit_percent_refusals_write_nothing(tmp_path, monkeypatch, subscription, bad):
    mod = _fc(tmp_path, monkeypatch)
    con = mod.connect()
    with pytest.raises(ValueError):
        mod.set_subscription_value(con, "model_use_limit_percent", subscription, bad)
    assert con.execute(
        "SELECT COUNT(*) FROM subscription_setting").fetchone()[0] == 0


def test_model_use_limit_percent_accepts_gemini_s_own_bucket(tmp_path, monkeypatch):
    mod = _fc(tmp_path, monkeypatch)
    con = mod.connect()
    changed, value = mod.set_subscription_value(
        con, "model_use_limit_percent", "gemini", "argon-weekly=60")
    assert changed and value == "argon-weekly=60"


# ----------------------------------------------------------- reset_schedule


def test_reset_schedule_defaults(tmp_path, monkeypatch, capsys):
    mod = _fc(tmp_path, monkeypatch)
    mod.connect().close()
    rc, out, _err = _get(mod, "reset_schedule", "claude", capsys)
    assert json.loads(out)["value"] == "weekly=Tuesday 11:00 America/New_York"
    rc, out, _err = _get(mod, "reset_schedule", "codex", capsys)
    assert json.loads(out)["value"] == "weekly=Wednesday 20:47 America/New_York"


@pytest.mark.parametrize("bad", [
    "weekly=Funday 11:00 America/New_York",
    "weekly=Tuesday 25:00 America/New_York",
    "weekly=Tuesday 11:00 Not/AZone",
    "weekly=Tuesday 11:00",
    "weekly=Tuesday 11:00 America/New_York|weekly=Wednesday 12:00 UTC",
])
def test_reset_schedule_refusals_write_nothing(tmp_path, monkeypatch, bad):
    mod = _fc(tmp_path, monkeypatch)
    con = mod.connect()
    with pytest.raises(ValueError):
        mod.set_subscription_value(con, "reset_schedule", "claude", bad)
    assert con.execute(
        "SELECT COUNT(*) FROM subscription_setting").fetchone()[0] == 0


def test_reset_schedule_set_get_unset(tmp_path, monkeypatch, capsys):
    mod = _fc(tmp_path, monkeypatch)
    assert mod.main(
        ["set", "reset_schedule", "weekly=Friday 09:00 America/New_York",
         "--subscription", "gemini"]) == 0
    capsys.readouterr()
    rc, out, _err = _get(mod, "reset_schedule", "gemini", capsys)
    assert json.loads(out)["value"] == "weekly=Friday 09:00 America/New_York"
    assert mod.parse_reset_schedule(json.loads(out)["value"]) == {
        "weekly": ("Friday", "09:00", "America/New_York")}
    assert mod.main(["unset", "reset_schedule", "--subscription", "gemini"]) == 0
    capsys.readouterr()
    rc, out, _err = _get(mod, "reset_schedule", "gemini", capsys)
    assert json.loads(out)["value"] == "weekly=Wednesday 17:37 America/New_York"


# --------------------------------------------------------- D4: reconstruction


def test_a_ledger_rebuild_restores_the_rows(tmp_path, monkeypatch):
    mod = _fc(tmp_path, monkeypatch)
    con = mod.connect()
    mod.set_subscription_value(con, "auto_use_limit_percent", "claude", "70", actor="cli:t")
    mod.set_subscription_value(con, "expected_windows", "gemini", "weekly", actor="cli:t")
    mod.set_subscription_value(con, "model_use_limit_percent", "claude", "fable=50",
                               actor="cli:t")
    mod.unset_subscription_value(con, "model_use_limit_percent", "claude", actor="cli:t")
    con.close()

    _collect_events(tmp_path, monkeypatch)
    con = sqlite3.connect(tmp_path / "fleet.db")
    con.execute("DROP TABLE subscription_setting")
    con.commit()

    report = mod.reconstruct_subscription_setting(con)
    assert report["action"] == "reconstructed"
    assert con.execute(
        "SELECT subscription, key, value FROM subscription_setting ORDER BY subscription, key"
    ).fetchall() == [("claude", "auto_use_limit_percent", "70"),
                     ("gemini", "expected_windows", "weekly")]
    assert any("reconstructed" in line
               for line in mod.describe_subscription_reconstruction(report))


def test_subscription_replay_is_skipped_by_the_fleet_scoped_reconstruction(
        tmp_path, monkeypatch):
    mod = _fc(tmp_path, monkeypatch)
    con = mod.connect()
    mod.set_subscription_value(con, "auto_use_limit_percent", "claude", "70", actor="cli:t")
    mod.set_value(con, "dispatch_cap", "3", actor="cli:t")
    con.close()
    _collect_events(tmp_path, monkeypatch)
    con = sqlite3.connect(tmp_path / "fleet.db")
    con.execute("DELETE FROM fleet_setting")
    con.commit()
    report = mod.reconstruct_fleet_setting(con)
    assert report["action"] == "reconstructed"
    assert con.execute("SELECT key, value FROM fleet_setting").fetchall() == [
        ("dispatch_cap", "3")]


def test_a_surviving_subscription_setting_table_is_compared_not_changed(tmp_path, monkeypatch):
    mod = _fc(tmp_path, monkeypatch)
    con = mod.connect()
    mod.set_subscription_value(con, "auto_use_limit_percent", "claude", "70", actor="cli:t")
    con.close()
    _collect_events(tmp_path, monkeypatch)
    con = sqlite3.connect(tmp_path / "fleet.db")
    con.execute("UPDATE subscription_setting SET value='60'")
    con.commit()
    report = mod.reconstruct_subscription_setting(con)
    assert report["action"] == "compared"
    assert con.execute("SELECT value FROM subscription_setting").fetchone() == ("60",)
    assert report["differs"] == [(("claude", "auto_use_limit_percent"), "60", "70")]

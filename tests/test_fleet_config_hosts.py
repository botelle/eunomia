"""Tests for the host-scoped limits (plan 0286): `bin/fleet-config`'s host
write path, `fleet-hosts set|unset|limit|list`, and the ledger rebuild.

Run: python3 -m pytest tests/test_fleet_config_hosts.py -q
"""
import importlib.machinery
import importlib.util
import json
import os
import sqlite3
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


@pytest.fixture
def env(tmp_path, monkeypatch):
    conf = tmp_path / "hosts.conf"
    conf.write_text("host: opshost sims=3\nhost: buildhost xcode=2 ci=4 ci-linux=2 sims=3\n")
    monkeypatch.setenv("FLEET_DB", str(tmp_path / "fleet.db"))
    monkeypatch.setenv("EUNOMIA_FLEET_DIR", str(tmp_path))
    monkeypatch.setenv("FLEET_HOSTS_CONF", str(conf))
    monkeypatch.setenv("USER", "operator")
    return tmp_path


def _cli(*args):
    return subprocess.run([sys.executable, str(BIN / "fleet-hosts"), *args],
                          env=dict(os.environ), capture_output=True, text=True)


def _events(fdir):
    p = Path(fdir) / "events.jsonl"
    if not p.exists():
        return []
    evs = [json.loads(l) for l in p.read_text().splitlines() if l.strip()]
    return [e for e in evs if e["type"] == "fleet-setting-changed"]


def _count(env, table):
    con = sqlite3.connect(env / "fleet.db")
    try:
        return con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    except sqlite3.OperationalError:
        return 0
    finally:
        con.close()


def test_set_writes_row_change_and_event_and_reads_back(env):
    r = _cli("set", "buildhost", "ci", "3")
    assert r.returncode == 0, r.stderr
    con = sqlite3.connect(env / "fleet.db")
    assert con.execute("SELECT host, key, value, updated_by FROM host_setting"
                       ).fetchall() == [("buildhost", "ci", 3, "cli:operator")]
    assert con.execute("SELECT host, key, old, new, actor FROM host_setting_change"
                       ).fetchall() == [("buildhost", "ci", None, 3, "cli:operator")]
    evs = _events(env)
    assert len(evs) == 1
    assert evs[0]["detail"] == {"key": "ci", "host": "buildhost", "old": None, "new": 3}
    assert set(evs[0]["detail"]) == set(_load("fleet-config").HOST_EVENT_DETAIL_KEYS)
    assert _cli("limit", "buildhost", "ci").stdout.strip() == "3"
    lst = _cli("list").stdout.splitlines()
    assert "ci=3(owner)" in lst[1] and "xcode=2(hosts.conf)" in lst[1]


def test_actor_flag(env):
    assert _cli("set", "buildhost", "ci", "3", "--actor", "lynceus:owner").returncode == 0
    assert _events(env)[0]["actor"] == "lynceus:owner"


@pytest.mark.parametrize("host,key,n", [
    ("cihost", "ci", "3"), ("buildhost", "gpu", "3"), ("buildhost", "ci", "65"),
    ("buildhost", "ci", "-1"), ("buildhost", "ci", "x"), ("buildhost", "ci", "3.0")])
def test_refusals_write_nothing(env, host, key, n):
    r = _cli("set", host, key, n)
    assert r.returncode == 2 and r.stderr.startswith("fleet-hosts:")
    assert _count(env, "host_setting") == 0 and _count(env, "host_setting_change") == 0
    assert _events(env) == []


def test_setting_the_value_in_force_writes_nothing(env):
    _cli("set", "buildhost", "ci", "3")
    assert _cli("set", "buildhost", "ci", "3").returncode == 0
    assert _count(env, "host_setting_change") == 1 and len(_events(env)) == 1


def test_unset_returns_the_seed_value(env):
    _cli("set", "buildhost", "ci", "9")
    assert _cli("unset", "buildhost", "ci").returncode == 0
    assert _count(env, "host_setting") == 0
    assert _cli("limit", "buildhost", "ci").stdout.strip() == "4"
    assert _events(env)[-1]["detail"] == {"key": "ci", "host": "buildhost", "old": 9, "new": None}
    assert _cli("unset", "buildhost", "ci").returncode == 0      # nothing to remove
    assert len(_events(env)) == 2


def test_a_failed_event_rolls_back_both_tables(env, monkeypatch):
    mod = _load("fleet-config")
    con = mod.connect()

    def boom(*a, **k):
        raise mod.LedgerAppendFailed("nope")
    monkeypatch.setattr(mod, "_emit_event", boom)
    with pytest.raises(mod.LedgerAppendFailed):
        mod.set_host_value(con, "ci", "buildhost", 3, actor="cli:t")
    assert con.execute("SELECT COUNT(*) FROM host_setting").fetchone()[0] == 0
    assert con.execute("SELECT COUNT(*) FROM host_setting_change").fetchone()[0] == 0


def _ledger_db(env, mod, details):
    con = sqlite3.connect(env / "ledger.db")
    con.executescript("CREATE TABLE event (type TEXT, source TEXT, line INTEGER, "
                      "detail_json TEXT)")
    for i, d in enumerate(details):
        con.execute("INSERT INTO event VALUES ('fleet-setting-changed','s',?,?)",
                    (i, json.dumps(d)))
    return con


def test_reconstruction_restores_and_never_edits_a_surviving_table(env):
    mod = _load("fleet-config")
    details = [
        {"key": "ci", "host": "buildhost", "old": None, "new": 3},
        {"key": "sims", "host": "buildhost", "old": 3, "new": 5},
        {"key": "sims", "host": "buildhost", "old": 5, "new": None},
        {"key": "ci", "host": "buildhost", "old": 3, "new": 6},
    ]
    con = _ledger_db(env, mod, details)
    rep = mod.reconstruct_host_setting(con)
    assert rep["action"] == "reconstructed"
    assert con.execute("SELECT host, key, value FROM host_setting").fetchall() == [
        ("buildhost", "ci", 6)]
    con.execute("UPDATE host_setting SET value=1")
    rep = mod.reconstruct_host_setting(con)
    assert rep["action"] == "compared" and rep["differs"] == [(("buildhost", "ci"), 1, 6)]
    assert con.execute("SELECT value FROM host_setting").fetchone() == (1,)


def test_incomplete_ledger_refuses_and_other_reconstructions_ignore_host_events(env):
    mod = _load("fleet-config")
    con = _ledger_db(env, mod, [{"key": "ci", "host": "buildhost", "old": None, "new": 3}])
    assert mod.reconstruct_host_setting(con, ledger_complete=False)["action"] == "refused"
    assert mod.reconstruct_fleet_setting(con)["action"] == "none"
    assert mod.reconstruct_repo_setting(con)["action"] == "none"
    assert mod.reconstruct_subscription_setting(con)["action"] == "none"
    assert mod.replay_events([json.dumps({"key": "ci", "host": "h", "new": 3})]) == ({}, 0)


def test_fallback_to_last_known_then_hosts_conf(env):
    _cli("set", "buildhost", "ci", "3")
    assert _cli("limit", "buildhost", "ci").stdout.strip() == "3"     # writes the last file
    last = env / "host-limits.last.json"
    assert json.loads(last.read_text())["limits"]["buildhost"]["ci"] == 3
    (env / "fleet.db").unlink()
    r = _cli("limit", "buildhost", "ci")
    assert r.stdout.strip() == "3" and "last-known" in r.stderr
    assert "(last-known)" in _cli("list").stdout
    last.unlink()
    r = _cli("limit", "buildhost", "ci")
    assert r.stdout.strip() == "4" and "hosts.conf" in r.stderr


def test_table_missing_counts_as_unreadable(env):
    sqlite3.connect(env / "fleet.db").execute("CREATE TABLE x (a)").connection.commit()
    r = _cli("limit", "buildhost", "ci")
    assert r.stdout.strip() == "4" and "unreadable" in r.stderr


def test_unknown_host_limit_is_zero(env):
    assert _cli("limit", "cihost", "ci").stdout.strip() == "0"


def test_collect_wires_the_reconstruction_and_classifies_the_tables(env):
    collect = _load("fleet-collect")
    assert {"host_setting", "host_setting_change"} <= collect.DURABLE_TABLES
    assert hasattr(collect, "_reconstruct_host_setting")

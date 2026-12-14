"""Tests for plan 0263: a Claude version with no `config/model-prices.json`
row is costed at its predecessor's price and the figure is marked estimated,
both in `bin/fleet-reviews --report` and in `bin/fleet-credits`' ledger.

`bin/fleet-reviews` learns a model's predecessor from `bin/fleet-families
previous` (plan 0261), which reads the `claude_family_change` table. These
tests seed that table directly with the same shape `bin/fleet-families`
itself writes — the same choice `tests/test_fleet_families.py` makes — rather
than running a real probe.
"""
import importlib.machinery
import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest

BIN = Path(__file__).resolve().parent.parent / "bin"
CONFIG = Path(__file__).resolve().parent.parent / "config"
SHIPPED = CONFIG / "model-prices.json"

_ENV = ("FLEET_DB", "FORGEJO_API", "FLEET_FORGEJO_URL", "FLEET_FORGE_OWNER",
        "FLEET_REVIEW_REPOS", "FLEET_REVIEWER", "FLEET_OVERDUE_SECONDS")

FABLE_1 = "claude-fable-5-1"
FABLE_2 = "claude-fable-5-2"
FABLE_3 = "claude-fable-5-3"
FABLE_4 = "claude-fable-5-4"
FABLE_5 = "claude-fable-5-5"
FABLE_6 = "claude-fable-5-6"
FABLE_7 = "claude-fable-5-7"
# The versions these tests need to have NO price row. The shipped sheet gained a
# real claude-fable-5-2 row on 2026-12-02, so the tests no longer lean on what
# the owner's sheet happens to lack: they read a copy with these rows removed.
_UNPRICED = (FABLE_2, FABLE_3, FABLE_4, FABLE_5, FABLE_6, FABLE_7)


def _sheet(directory):
    """The shipped price sheet minus any row for an `_UNPRICED` version."""
    path = Path(directory) / "prices-without-later-fable.json"
    rows = [r for r in json.loads(SHIPPED.read_text())
            if r.get("model") not in _UNPRICED]
    path.write_text(json.dumps(rows))
    return path


# --------------------------------------------------------------- fleet-reviews


def _load_reviews(db, **env):
    for k in _ENV:
        os.environ.pop(k, None)
    os.environ["FLEET_DB"] = str(db)
    os.environ["FLEET_REVIEW_REPOS"] = "demo"
    os.environ["FLEET_REVIEWER"] = "revbot"
    for k, v in env.items():
        os.environ[k] = v
    loader = importlib.machinery.SourceFileLoader("fleet_reviews_est", str(BIN / "fleet-reviews"))
    spec = importlib.util.spec_from_loader("fleet_reviews_est", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    mod._FAILURES.clear()
    mod.PRICES_PATH = _sheet(Path(db).parent)
    return mod


def _con(mod, db):
    con = sqlite3.connect(db)
    con.executescript(mod.SCHEMA)
    mod._migrate(con)
    return con


def _seed_family_changes(db, chain):
    """`chain`: ids oldest first, e.g. [FABLE_1, FABLE_2, FABLE_3] records
    FABLE_1 -> FABLE_2 -> FABLE_3. Builds `claude_family_change` with exactly
    the columns `bin/fleet-families`' own SCHEMA gives it, since
    `previous_for` reads that table by name."""
    con = sqlite3.connect(db)
    con.execute("""
        CREATE TABLE IF NOT EXISTS claude_family (
          family TEXT NOT NULL PRIMARY KEY, cli_model TEXT NOT NULL,
          cli_version TEXT NOT NULL, cli_path TEXT NOT NULL,
          bridge_model TEXT, bridge_cli_model TEXT,
          created_at REAL NOT NULL, updated_at REAL NOT NULL)
    """)
    con.execute("""
        CREATE TABLE IF NOT EXISTS claude_family_change (
          family TEXT NOT NULL, old_model TEXT, new_model TEXT NOT NULL,
          source TEXT NOT NULL, cli_version TEXT NOT NULL, paged_at REAL,
          created_at REAL NOT NULL, updated_at REAL NOT NULL)
    """)
    t = time.time()
    for i in range(len(chain) - 1):
        con.execute(
            "INSERT INTO claude_family_change (family, old_model, new_model, "
            "source, cli_version, paged_at, created_at, updated_at) VALUES "
            "('fable', ?, ?, 'cli', '1.0.0', ?, ?, ?)",
            (chain[i], chain[i + 1], t + i, t + i, t + i))
    con.commit()
    con.close()


def _prices(mod):
    return mod.load_prices(mod.PRICES_PATH)


def test_an_unpriced_version_is_costed_at_its_predecessors_price(tmp_path):
    db = tmp_path / "f.db"
    mod = _load_reviews(db)
    _seed_family_changes(db, [FABLE_1, FABLE_2])
    prices = _prices(mod)
    cost, priced_as = mod.cost_for(prices, FABLE_2, "2026-11-05T00:00:00Z",
                                   1_000_000, 0, 0, 0)
    expected, expected_priced_as = mod.cost_for(prices, FABLE_1, "2026-11-05T00:00:00Z",
                                                1_000_000, 0, 0, 0)
    assert priced_as == FABLE_1
    assert expected_priced_as is None
    assert cost == expected


def test_adding_the_real_row_removes_the_estimate_with_no_restart(tmp_path):
    db = tmp_path / "f.db"
    mod = _load_reviews(db)
    _seed_family_changes(db, [FABLE_1, FABLE_2])
    prices = _prices(mod)
    _, priced_as = mod.cost_for(prices, FABLE_2, "2026-11-05T00:00:00Z", 1_000_000, 0, 0, 0)
    assert priced_as == FABLE_1

    scratch = tmp_path / "prices.json"
    rows = json.loads(mod.PRICES_PATH.read_text())
    rows.append({"model": FABLE_2, "checked_on": "2026-12-01",
                "source": "https://example/x", "input": 99.0, "output": 99.0})
    scratch.write_text(json.dumps(rows))
    new_prices = mod.load_prices(scratch)
    cost, priced_as = mod.cost_for(new_prices, FABLE_2, "2026-12-01T00:00:00Z",
                                   1_000_000, 0, 0, 1_000_000)
    assert priced_as is None
    assert cost == 99.0 + 99.0


def test_no_row_and_no_change_row_is_a_dash(tmp_path):
    db = tmp_path / "f.db"
    mod = _load_reviews(db)
    # no claude_family_change table at all
    prices = _prices(mod)
    assert mod.cost_for(prices, "claude-fable-5-9000", "2026-11-05T00:00:00Z",
                        1, 0, 0, 1) == (None, None)
    assert mod.cost_for(prices, "muse-wonder-1.0", "2026-11-05T00:00:00Z",
                        1, 0, 0, 1) == (None, None)


def test_a_two_step_chain_is_priced_as_the_oldest_priced_ancestor(tmp_path):
    db = tmp_path / "f.db"
    mod = _load_reviews(db)
    _seed_family_changes(db, [FABLE_1, FABLE_2, FABLE_3])
    prices = _prices(mod)
    cost, priced_as = mod.cost_for(prices, FABLE_3, "2026-11-05T00:00:00Z",
                                   1_000_000, 0, 0, 0)
    expected, _ = mod.cost_for(prices, FABLE_1, "2026-11-05T00:00:00Z", 1_000_000, 0, 0, 0)
    assert priced_as == FABLE_1
    assert cost == expected


def test_a_chain_longer_than_five_steps_is_a_dash(tmp_path):
    db = tmp_path / "f.db"
    mod = _load_reviews(db)
    # FABLE_1 is priced; FABLE_7 is six hops away from it (1->2->3->4->5->6->7)
    _seed_family_changes(db, [FABLE_1, FABLE_2, FABLE_3, FABLE_4, FABLE_5, FABLE_6, FABLE_7])
    prices = _prices(mod)
    assert mod.cost_for(prices, FABLE_7, "2026-11-05T00:00:00Z", 1, 0, 0, 1) == (None, None)


# ----------------------------------------------------------- --report output


def test_report_marks_an_estimated_cost_and_total_with_a_tilde(tmp_path, capsys):
    db = tmp_path / "f.db"
    mod = _load_reviews(db)
    con = _con(mod, db)
    _seed_family_changes(db, [FABLE_1, FABLE_2])
    con.execute(
        "INSERT INTO review (forgejo_id, repo, pr, round, reviewer, model, verdict, "
        "submitted_at, usage_in, usage_cached, usage_cache_write, usage_out, usage_seconds) "
        "VALUES (1,'operator/demo',7,1,'revbot',?,'APPROVED',"
        "'2026-11-05T10:00:00Z',1000000,0,0,0,20)", (FABLE_2,))
    con.commit()
    mod.report(con)
    out = capsys.readouterr().out
    model_line = [l for l in out.splitlines() if l.startswith(FABLE_2)][0]
    assert "~$" in model_line
    assert f"estimated: {FABLE_2} priced as {FABLE_1}" in out
    total_line = [l for l in out.splitlines() if "API-equivalent" in l and "pull requests" in l][0]
    assert "~$" in total_line
    pr_lines = [l for l in out.splitlines() if l.startswith("operator/demo")]
    assert any("~$" in l for l in pr_lines)


def test_report_with_no_estimate_has_no_tilde_anywhere(tmp_path, capsys):
    db = tmp_path / "f.db"
    mod = _load_reviews(db)
    con = _con(mod, db)
    con.execute(
        "INSERT INTO review (forgejo_id, repo, pr, round, reviewer, model, verdict, "
        "submitted_at, usage_in, usage_cached, usage_cache_write, usage_out, usage_seconds) "
        "VALUES (1,'operator/demo',7,1,'revbot','claude-sonnet-5-5','APPROVED',"
        "'2026-11-05T10:00:00Z',1000000,0,0,0,20)")
    con.commit()
    mod.report(con)
    out = capsys.readouterr().out
    assert "~" not in out
    assert "estimated:" not in out


# -------------------------------------------------------------- fleet-credits


def _load_credits(name="fleet_credits_est"):
    loader = importlib.machinery.SourceFileLoader(name, str(BIN / "fleet-credits"))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


@pytest.fixture
def credits_env(tmp_path, monkeypatch):
    d = tmp_path / ".fleet"
    d.mkdir()
    monkeypatch.setenv("FLEET_DB", str(d / "fleet.db"))
    monkeypatch.setenv("EUNOMIA_FLEET_DIR", str(d))
    for k in ("FLEET_CREDITS_PER_PR_USD", "FLEET_CREDITS_MONTHLY_USD", "FLEET_NTFY_URL",
              "FLEET_ANGELIA_URL"):
        monkeypatch.delenv(k, raising=False)
    return dict(os.environ)


@pytest.fixture
def fc(credits_env, monkeypatch):
    mod = _load_credits()
    monkeypatch.setattr(mod, "NOTIFY", lambda title, body: None)
    return mod


def run_credits(env, *args):
    return subprocess.run([sys.executable, str(BIN / "fleet-credits"), *args],
                          capture_output=True, text=True, env=env)


def test_record_estimated_flag_stores_1_and_without_it_stores_0(fc, credits_env):
    fc.record("operator/demo", 1, "claude-fable-5-2", 1.23, "s1", estimated=True)
    fc.record("operator/demo", 2, "claude-fable-5-1", 2.00, "s2")
    con = sqlite3.connect(credits_env["FLEET_DB"])
    rows = dict(con.execute("SELECT pr, estimated FROM credit_spend ORDER BY pr").fetchall())
    assert rows == {1: 1, 2: 0}


def test_record_job_estimated_flag_stores_1_and_without_it_stores_0(fc, credits_env):
    fc.cmd_grant("partner-a", 10.0, None)
    fc.record_job("job-1", "partner-a", "claude-fable-5-2", 1.00, "s1", estimated=True)
    fc.record_job("job-2", "partner-a", "claude-fable-5-1", 1.00, "s2")
    con = sqlite3.connect(credits_env["FLEET_DB"])
    rows = dict(con.execute("SELECT job, estimated FROM credit_job_spend ORDER BY job").fetchall())
    assert rows == {"job-1": 1, "job-2": 0}


def test_an_existing_database_without_the_column_gains_it_and_keeps_its_rows(tmp_path, monkeypatch):
    d = tmp_path / ".fleet"
    d.mkdir()
    db = d / "fleet.db"
    monkeypatch.setenv("FLEET_DB", str(db))
    monkeypatch.setenv("EUNOMIA_FLEET_DIR", str(d))
    con = sqlite3.connect(str(db))
    con.execute("""CREATE TABLE credit_spend (
        id INTEGER PRIMARY KEY, window_id INTEGER, repo TEXT NOT NULL, pr INTEGER NOT NULL,
        model TEXT NOT NULL, usd REAL NOT NULL, session_id TEXT NOT NULL,
        created_at REAL NOT NULL, updated_at REAL NOT NULL)""")
    con.execute("""CREATE TABLE credit_job_spend (
        id INTEGER PRIMARY KEY, grant_id INTEGER, window_id INTEGER, job TEXT NOT NULL,
        principal TEXT NOT NULL, model TEXT NOT NULL, usd REAL NOT NULL,
        session_id TEXT NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL)""")
    t = time.time()
    con.execute("INSERT INTO credit_spend (id, window_id, repo, pr, model, usd, session_id, "
               "created_at, updated_at) VALUES (1, NULL, 'operator/demo', 1, 'claude-fable-5-1', "
               "1.5, 'old', ?, ?)", (t, t))
    con.commit()
    con.close()

    mod = _load_credits("fleet_credits_migrate")
    con = mod._connect()
    cols = {r[1] for r in con.execute("PRAGMA table_info(credit_spend)")}
    assert "estimated" in cols
    row = con.execute("SELECT usd, estimated FROM credit_spend WHERE id=1").fetchone()
    assert tuple(row) == (1.5, 0)
    job_cols = {r[1] for r in con.execute("PRAGMA table_info(credit_job_spend)")}
    assert "estimated" in job_cols
    con.close()


def test_schema_has_estimated_not_null_on_both_spend_tables(tmp_path, monkeypatch):
    d = tmp_path / ".fleet"
    d.mkdir()
    monkeypatch.setenv("FLEET_DB", str(d / "fleet.db"))
    monkeypatch.setenv("EUNOMIA_FLEET_DIR", str(d))
    mod = _load_credits("fleet_credits_schema")
    con = mod._connect()
    for table in ("credit_spend", "credit_job_spend"):
        info = {r[1]: r for r in con.execute(f"PRAGMA table_info({table})")}
        assert info["estimated"][3] == 1, f"{table}.estimated must be NOT NULL"
    con.close()


def test_status_json_reports_the_estimated_share(fc, credits_env):
    fc.record("operator/demo", 1, "claude-fable-5-2", 3.0, "s1", estimated=True)
    fc.record("operator/demo", 1, "claude-fable-5-1", 1.0, "s2")
    out = fc.cmd_status(True)
    assert out == 0
    r = run_credits(credits_env, "status", "--json")
    s = json.loads(r.stdout)
    assert s["month_spent_usd"] == 4.0
    assert s["month_spent_estimated_usd"] == 3.0
    pr = [p for p in s["prs"] if p["repo"] == "operator/demo" and p["pr"] == 1][0]
    assert pr["spent_usd"] == 4.0
    assert pr["estimated_usd"] == 3.0


def test_a_cap_is_reached_by_estimated_dollars_exactly_as_by_others(fc, credits_env, monkeypatch):
    monkeypatch.setenv("FLEET_CREDITS_PER_PR_USD", "5")
    monkeypatch.setenv("FLEET_CREDITS_MONTHLY_USD", "100")
    # An all-estimated spend must count against the per-PR cap exactly as an
    # exact one would -- `totals()` sums `usd` with no `estimated` filter.
    fc.record("operator/demo", 1, "claude-fable-5-1", 5.0, "s1", estimated=True)
    con = sqlite3.connect(credits_env["FLEET_DB"])
    con.row_factory = sqlite3.Row
    spent, reserved = fc.totals(con, fc.now(), "operator/demo", 1)
    per_pr, _ = fc.caps()
    assert spent == 5.0 and spent >= per_pr

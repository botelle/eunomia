"""Tests for `bin/fleet-families` (plan 0261): which full Claude version each
family name resolves to on the installed CLI, stored once per CLI build,
paged once per change, with an owner bridge to a named full version.

A stub `claude` on `PATH`, configured per test through one JSON file
(`FAKE_CLAUDE_CONFIG`), stands in for the real CLI:

  * `claude --version` prints `config["version"]`.
  * `claude -p --model <X> --output-format stream-json --verbose` reads one
    line of stdin (the prompt), then — looked up by `<X>`:
      - in `config["hang"]`: sleeps far past any timeout this file uses,
        so the probe must time out and kill it;
      - in `config["no_init"]`: exits immediately with no output at all;
      - otherwise: prints one init event naming `config["answers"].get(X, X)`
        (or `config["bad"].get(X)` when present, which wins), flushes, waits
        `config["post_init_delay"]` seconds (default long enough that a
        probe which failed to kill the process in time would still be
        running), appends `<X>\\n` to `config["marker"]` if set, then prints
        one result event with `modelUsage` from `config["usage"].get(X)` —
        default `{answer: {...}}` — and exits.
  * every `--model` invocation (never a bare `--version` one) appends `<X>\\n`
    to `FAKE_CLAUDE_CALLS`, so a test can assert exactly how many model
    processes a call started.
"""
import importlib.machinery
import importlib.util
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

import pytest

BIN = Path(__file__).resolve().parent.parent / "bin"

FAMILIES = ("fable", "opus", "sonnet", "haiku")
DEFAULT_ANSWERS = {"fable": "claude-fable-5-1", "opus": "claude-opus-5-5",
                   "sonnet": "claude-sonnet-5-5", "haiku": "claude-haiku-5-5"}


def _load_families():
    loader = importlib.machinery.SourceFileLoader("fleet_families", str(BIN / "fleet-families"))
    spec = importlib.util.spec_from_loader("fleet_families", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


_STUB_CLAUDE = r'''#!__PY__
import json, os, sys, time

cfg = json.load(open(os.environ["FAKE_CLAUDE_CONFIG"]))

if sys.argv[1:] == ["--version"]:
    sys.stdout.write(cfg.get("version", "0.0.0") + "\n")
    sys.exit(0)

model_arg = sys.argv[sys.argv.index("--model") + 1]
sys.stdin.readline()

calls = os.environ.get("FAKE_CLAUDE_CALLS")
if calls:
    with open(calls, "a") as fh:
        fh.write(model_arg + "\n")

if model_arg in cfg.get("hang", []):
    time.sleep(3600)
    sys.exit(0)

if model_arg in cfg.get("no_init", []):
    sys.exit(0)

answer = cfg.get("bad", {}).get(model_arg) or cfg.get("answers", {}).get(model_arg, model_arg)
print(json.dumps({"type": "system", "subtype": "init", "model": answer}))
sys.stdout.flush()

time.sleep(cfg.get("post_init_delay", 2.0))

marker = cfg.get("marker")
if marker:
    with open(marker, "a") as fh:
        fh.write(model_arg + "\n")

usage = cfg.get("usage", {}).get(model_arg, {answer: {"outputTokens": 1}})
print(json.dumps({"type": "result", "is_error": False, "result": "ok",
                  "modelUsage": usage}))
sys.exit(0)
'''


def _write_stub(tmp_path, config):
    bindir = tmp_path / "fakebin"
    bindir.mkdir(exist_ok=True)
    fake = bindir / "claude"
    fake.write_text(_STUB_CLAUDE.replace("__PY__", sys.executable))
    fake.chmod(0o755)
    config_path = tmp_path / "claude-config.json"
    config.setdefault("marker", str(tmp_path / "marker"))
    config_path.write_text(json.dumps(config))
    return bindir, config_path


@pytest.fixture
def setup(tmp_path, monkeypatch):
    """Returns (mod, con, orch, calls_path, config, marker_path). `mod` is a
    fresh load of `bin/fleet-families`; `con` is its own RW connection onto
    an isolated `fleet.db`; `orch` is a stand-in for `bin/orchestrator` whose
    `notify` records every page, never reaching the network."""
    config = {"version": "2.1.301", "answers": dict(DEFAULT_ANSWERS)}
    bindir, config_path = _write_stub(tmp_path, config)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_CLAUDE_CONFIG", str(config_path))
    calls_path = tmp_path / "calls.log"
    monkeypatch.setenv("FAKE_CLAUDE_CALLS", str(calls_path))
    db_path = tmp_path / "fleet.db"

    mod = _load_families()
    con = mod.connect_db(str(db_path))

    class _Orch:
        def __init__(self):
            self.pages = []

        def notify(self, title, body=""):
            self.pages.append((title, body))

    orch = _Orch()
    yield mod, con, orch, calls_path, config_path, Path(config["marker"])
    con.close()


class _TTY:
    def isatty(self):
        return True


def _as_owner(mod, monkeypatch):
    """`bridge`/`unbridge` refuse without a terminal; this makes
    `sys.stdin.isatty()` true for the duration of the test. `mod.sys` is the
    one process-wide `sys` module (not a per-load copy), so this goes
    through `monkeypatch.setattr` — never a bare assignment — exactly the
    rule `tests/conftest.py` states at the top of this suite."""
    monkeypatch.setattr(mod.sys, "stdin", _TTY())


def _set_config(config_path, config):
    config_path.write_text(json.dumps(config))


def _calls(calls_path):
    if not calls_path.exists():
        return []
    return [l for l in calls_path.read_text().splitlines() if l]


def _family_row(con, family):
    row = con.execute(
        "SELECT family, cli_model, cli_version, cli_path, bridge_model, "
        "bridge_cli_model, created_at, updated_at FROM claude_family WHERE family=?",
        (family,)).fetchone()
    cols = ("family", "cli_model", "cli_version", "cli_path", "bridge_model",
            "bridge_cli_model", "created_at", "updated_at")
    return dict(zip(cols, row)) if row else None


def _changes(con, family=None):
    if family is None:
        return con.execute(
            "SELECT family, old_model, new_model, source, cli_version, paged_at "
            "FROM claude_family_change ORDER BY created_at, rowid").fetchall()
    return con.execute(
        "SELECT family, old_model, new_model, source, cli_version, paged_at "
        "FROM claude_family_change WHERE family=? ORDER BY created_at, rowid",
        (family,)).fetchall()


# ---------------------------------------------------------- D2: refresh (1,2)
def test_unchanged_path_and_version_starts_no_model_process(setup):
    mod, con, orch, calls_path, config_path, marker = setup
    rc1 = mod.refresh(con, orch, probe_timeout=5)
    assert rc1 == 0
    assert _calls(calls_path)  # the first fill actually probed

    calls_path.write_text("")
    rc2 = mod.refresh(con, orch, probe_timeout=5)
    assert rc2 == 0
    assert _calls(calls_path) == []


def test_changed_version_probes_all_four_families_once_each(setup):
    mod, con, orch, calls_path, config_path, marker = setup
    rc = mod.refresh(con, orch, probe_timeout=5)
    assert rc == 0
    calls = _calls(calls_path)
    assert sorted(calls) == sorted(FAMILIES)
    assert not marker.exists(), "the probe must be killed at the init event, not run to completion"
    for family in FAMILIES:
        row = _family_row(con, family)
        assert row["cli_model"] == DEFAULT_ANSWERS[family]
        assert row["cli_version"] == "2.1.301"


# ----------------------------------------------- D2/D3: one change, one page
def test_a_changed_answer_inserts_one_change_row_and_pages_once(setup):
    mod, con, orch, calls_path, config_path, marker = setup
    mod.refresh(con, orch, probe_timeout=5)  # first fill: no change, no page
    assert _changes(con) == []
    assert orch.pages == []

    cfg = json.loads(config_path.read_text())
    cfg["version"] = "2.2.0"
    cfg["answers"]["fable"] = "claude-fable-5-2"
    _set_config(config_path, cfg)

    rc = mod.refresh(con, orch, probe_timeout=5)
    assert rc == 0
    changes = _changes(con, "fable")
    assert len(changes) == 1
    family, old_model, new_model, source, cli_version, paged_at = changes[0]
    assert (old_model, new_model, source) == ("claude-fable-5-1", "claude-fable-5-2", "cli")
    assert paged_at is not None
    assert len(orch.pages) == 1
    title, body = orch.pages[0]
    assert "fable" in title
    assert "claude-fable-5-1" in body and "claude-fable-5-2" in body

    # a second refresh with nothing new sends no second page
    orch.pages.clear()
    rc2 = mod.refresh(con, orch, probe_timeout=5)
    assert rc2 == 0
    assert orch.pages == []
    assert len(_changes(con, "fable")) == 1


def test_a_crash_between_insert_and_page_is_recovered_without_a_second_page(setup):
    mod, con, orch, calls_path, config_path, marker = setup
    mod.refresh(con, orch, probe_timeout=5)

    # Simulate a crash right after the write committed but before the page
    # was sent: insert the change row directly, with paged_at left NULL,
    # bypassing _send_pending_pages entirely.
    now = time.time()
    existing = _family_row(con, "fable")
    con.execute(
        "UPDATE claude_family SET cli_model=? WHERE family='fable'",
        ("claude-fable-5-2",))
    con.execute(
        "INSERT INTO claude_family_change (family, old_model, new_model, source, "
        "cli_version, paged_at, created_at, updated_at) VALUES "
        "('fable', ?, 'claude-fable-5-2', 'cli', ?, NULL, ?, ?)",
        (existing["cli_model"], existing["cli_version"], now, now))
    con.commit()

    rc = mod.refresh(con, orch, probe_timeout=5)  # unchanged path/version: no spawn
    assert rc == 0
    assert len(orch.pages) == 1
    rows = _changes(con, "fable")
    assert len(rows) == 1
    assert rows[0][5] is not None  # paged_at now set

    orch.pages.clear()
    rc2 = mod.refresh(con, orch, probe_timeout=5)
    assert rc2 == 0
    assert orch.pages == []


def test_first_fill_of_an_empty_table_pages_nothing(setup):
    mod, con, orch, calls_path, config_path, marker = setup
    rc = mod.refresh(con, orch, probe_timeout=5)
    assert rc == 0
    assert _changes(con) == []
    assert orch.pages == []
    for family in FAMILIES:
        assert _family_row(con, family) is not None


# --------------------------------------------------------- D2 step 4: refusal
def test_bad_pattern_missing_init_and_a_hang_each_refuse_without_touching_the_row(setup):
    mod, con, orch, calls_path, config_path, marker = setup
    mod.refresh(con, orch, probe_timeout=5)  # first fill, all four stored

    cfg = json.loads(config_path.read_text())
    cfg["version"] = "2.3.0"
    cfg["bad"] = {"fable": "claude-fable-5-mythos-5"}
    cfg["no_init"] = ["opus"]
    cfg["hang"] = ["sonnet"]
    _set_config(config_path, cfg)

    rc = mod.refresh(con, orch, probe_timeout=1)
    assert rc == 1

    # the three refused families kept their prior row (same old version/path)
    for family in ("fable", "opus", "sonnet"):
        row = _family_row(con, family)
        assert row["cli_model"] == DEFAULT_ANSWERS[family]
        assert row["cli_version"] == "2.1.301"
    # haiku had no refusal and was restored under the new build
    haiku = _family_row(con, "haiku")
    assert haiku["cli_version"] == "2.3.0"

    assert _changes(con, "fable") == []
    assert _changes(con, "opus") == []
    assert _changes(con, "sonnet") == []

    titles = " ".join(t for t, _b in orch.pages)
    assert "fable" in titles and "opus" in titles and "sonnet" in titles
    assert "haiku" not in titles


# ------------------------------------------------------------- D2 step 6/D4
def test_bridge_puts_an_id_in_force_and_survives_an_unchanged_refresh(setup, monkeypatch):
    mod, con, orch, calls_path, config_path, marker = setup
    mod.refresh(con, orch, probe_timeout=5)
    db_path = con.execute("PRAGMA database_list").fetchone()[2]

    cfg = json.loads(config_path.read_text())
    cfg["usage"] = {"claude-fable-5-2": {"claude-fable-5-2": {"outputTokens": 1}}}
    _set_config(config_path, cfg)
    _as_owner(mod, monkeypatch)
    rc = mod.cmd_bridge(con, orch, "fable", "claude-fable-5-2")
    assert rc == 0

    assert mod.model_for("fable", db_path=db_path) == "claude-fable-5-2"
    row = _family_row(con, "fable")
    assert row["bridge_model"] == "claude-fable-5-2"
    assert row["bridge_cli_model"] == "claude-fable-5-1"
    changes = _changes(con, "fable")
    assert len(changes) == 1
    assert changes[0][:4] == ("fable", "claude-fable-5-1", "claude-fable-5-2", "bridge")
    assert len(orch.pages) == 1

    # unchanged CLI answer: the bridge survives a refresh
    orch.pages.clear()
    rc2 = mod.refresh(con, orch, probe_timeout=5)
    assert rc2 == 0
    row2 = _family_row(con, "fable")
    assert row2["bridge_model"] == "claude-fable-5-2"
    assert orch.pages == []
    assert len(_changes(con, "fable")) == 1


def test_a_refresh_whose_cli_answer_changed_expires_the_bridge(setup, monkeypatch):
    mod, con, orch, calls_path, config_path, marker = setup
    mod.refresh(con, orch, probe_timeout=5)

    cfg = json.loads(config_path.read_text())
    cfg["usage"] = {"claude-fable-5-2": {"claude-fable-5-2": {"outputTokens": 1}}}
    _set_config(config_path, cfg)
    _as_owner(mod, monkeypatch)
    assert mod.cmd_bridge(con, orch, "fable", "claude-fable-5-2") == 0

    orch.pages.clear()
    cfg = json.loads(config_path.read_text())
    cfg["version"] = "2.4.0"
    cfg["answers"]["fable"] = "claude-fable-5-3"
    _set_config(config_path, cfg)

    rc = mod.refresh(con, orch, probe_timeout=5)
    assert rc == 0
    row = _family_row(con, "fable")
    assert row["bridge_model"] is None and row["bridge_cli_model"] is None
    assert row["cli_model"] == "claude-fable-5-3"
    changes = _changes(con, "fable")
    assert len(changes) == 2
    assert changes[-1][:4] == ("fable", "claude-fable-5-2", "claude-fable-5-3", "bridge-expired")
    assert len(orch.pages) == 1


def test_bridge_refuses_without_a_terminal_a_wrong_family_pattern_and_a_mismatched_usage(
        setup, monkeypatch):
    mod, con, orch, calls_path, config_path, marker = setup
    mod.refresh(con, orch, probe_timeout=5)

    # 1. no terminal (pytest's own stdin is not a tty; no patching here)
    rc = mod.cmd_bridge(con, orch, "fable", "claude-fable-5-2")
    assert rc == 1
    assert _family_row(con, "fable")["bridge_model"] is None

    _as_owner(mod, monkeypatch)

    # 2. an opus-shaped id for the fable family
    rc2 = mod.cmd_bridge(con, orch, "fable", "claude-opus-5-5")
    assert rc2 == 1
    assert _family_row(con, "fable")["bridge_model"] is None

    # 3. matches the pattern, but the stub's modelUsage names a different id
    cfg = json.loads(config_path.read_text())
    cfg["usage"] = {"claude-fable-5-2": {"claude-fable-5-9": {"outputTokens": 1}}}
    _set_config(config_path, cfg)
    rc3 = mod.cmd_bridge(con, orch, "fable", "claude-fable-5-2")
    assert rc3 == 1
    assert _family_row(con, "fable")["bridge_model"] is None
    assert orch.pages == []


def test_unbridge_clears_it_with_source_bridge(setup, monkeypatch):
    mod, con, orch, calls_path, config_path, marker = setup
    mod.refresh(con, orch, probe_timeout=5)

    cfg = json.loads(config_path.read_text())
    cfg["usage"] = {"claude-fable-5-2": {"claude-fable-5-2": {"outputTokens": 1}}}
    _set_config(config_path, cfg)
    _as_owner(mod, monkeypatch)
    assert mod.cmd_bridge(con, orch, "fable", "claude-fable-5-2") == 0

    orch.pages.clear()
    rc = mod.cmd_unbridge(con, orch, "fable")
    assert rc == 0

    row = _family_row(con, "fable")
    assert row["bridge_model"] is None and row["bridge_cli_model"] is None
    assert row["cli_model"] == "claude-fable-5-1"
    changes = _changes(con, "fable")
    assert len(changes) == 2
    assert changes[-1][:4] == ("fable", "claude-fable-5-2", "claude-fable-5-1", "bridge")
    assert len(orch.pages) == 1


def test_unbridge_without_a_terminal_refuses(setup):
    mod, con, orch, calls_path, config_path, marker = setup
    assert mod.cmd_unbridge(con, orch, "fable") == 1


# --------------------------------------------------------------------- D5
def test_readers_return_none_or_exit_1_with_no_database_no_table_no_row(tmp_path):
    mod = _load_families()
    missing_db = str(tmp_path / "nope" / "fleet.db")
    assert mod.status_rows(db_path=missing_db) is None
    assert mod.model_for("fable", db_path=missing_db) is None
    assert mod.previous_for("claude-fable-5-2", db_path=missing_db) is None

    # a database exists, but neither table does
    bare_db = tmp_path / "bare.db"
    sqlite3.connect(str(bare_db)).close()
    assert mod.status_rows(db_path=str(bare_db)) is None
    assert mod.model_for("fable", db_path=str(bare_db)) is None
    assert mod.previous_for("claude-fable-5-2", db_path=str(bare_db)) is None

    # the table exists, but the row does not
    con = mod.connect_db(str(tmp_path / "real.db"))
    con.close()
    assert mod.model_for("fable", db_path=str(tmp_path / "real.db")) is None
    assert mod.previous_for("claude-fable-5-2", db_path=str(tmp_path / "real.db")) is None
    assert mod.status_rows(db_path=str(tmp_path / "real.db")) == []


# --------------------------------------------------------------------- D1/D6
def test_schema_has_not_null_created_at_and_updated_at_on_both_tables(setup):
    mod, con, orch, calls_path, config_path, marker = setup
    for table in ("claude_family", "claude_family_change"):
        cols = {row[1]: row[3] for row in con.execute(f"PRAGMA table_info({table})")}
        assert "created_at" in cols and cols["created_at"] == 1, (table, cols)
        assert "updated_at" in cols and cols["updated_at"] == 1, (table, cols)


def test_previous_for_finds_the_predecessor_of_a_bridged_id(setup, monkeypatch):
    mod, con, orch, calls_path, config_path, marker = setup
    mod.refresh(con, orch, probe_timeout=5)

    cfg = json.loads(config_path.read_text())
    cfg["usage"] = {"claude-fable-5-2": {"claude-fable-5-2": {"outputTokens": 1}}}
    _set_config(config_path, cfg)
    _as_owner(mod, monkeypatch)
    assert mod.cmd_bridge(con, orch, "fable", "claude-fable-5-2") == 0

    con.commit()
    db_path = con.execute("PRAGMA database_list").fetchone()[2]
    assert mod.previous_for("claude-fable-5-2", db_path=db_path) == "claude-fable-5-1"
    assert mod.previous_for("claude-fable-5-9000", db_path=db_path) is None

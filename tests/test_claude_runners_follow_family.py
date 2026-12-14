"""Plan 0262: a Claude runner takes its full version from its family
(`bin/fleet-families`, plan 0261), and a version the catalog has not met is
judged, for policy and tiers, as the predecessor it replaced.

`FLEET_DB` is isolated to a scratch path before `orchestrator` (and anything
that loads it) is imported in every test here — this fleet's own real
`fleet.db` already carries a family row (the owner bridged `fable` to
`claude-fable-5-2` on 2026-11-30), so a test that forgot to isolate it would
read the host's own state instead of the scenario it declares.
"""
import importlib.machinery
import importlib.util
import json
import time
from pathlib import Path

import pytest

BIN = Path(__file__).resolve().parent.parent / "bin"


def _load(name, mod_name):
    loader = importlib.machinery.SourceFileLoader(mod_name, str(BIN / name))
    spec = importlib.util.spec_from_loader(mod_name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


@pytest.fixture
def orch(tmp_path, monkeypatch):
    monkeypatch.setenv("FLEET_DB", str(tmp_path / "fleet.db"))
    return _load("orchestrator", "orch_follows")


@pytest.fixture
def fm(tmp_path, monkeypatch):
    monkeypatch.setenv("FLEET_DB", str(tmp_path / "fleet.db"))
    return _load("fleet-models", "fm_follows")


@pytest.fixture
def fam(tmp_path, monkeypatch):
    monkeypatch.setenv("FLEET_DB", str(tmp_path / "fleet.db"))
    return _load("fleet-families", "fam_follows")


@pytest.fixture
def mp(tmp_path, monkeypatch):
    monkeypatch.setenv("FLEET_DB", str(tmp_path / "fleet.db"))
    monkeypatch.setenv("EUNOMIA_FLEET_DIR", str(tmp_path / ".fleet"))
    return _load("mopsus", "mp_follows")


FOLLOWERS = {
    "sub-sonnet": ("sonnet", "claude-sonnet-5-5"),
    "sub-opus": ("opus", "claude-opus-5-5"),
    "sub-fable": ("fable", "claude-fable-5-1"),
    "sub-opus-5-5": ("opus", "claude-opus-5-5"),
    "sub-sonnet-5": ("sonnet", "claude-sonnet-5"),
    "api-sonnet": ("sonnet", "claude-sonnet-5-5"),
    "sub-haiku": ("haiku", "claude-haiku-5-5"),
}


def _seed_family(fam_mod, db_path, family, cli_model, now=None):
    """One `claude_family` fill — a first call establishes `cli_model` with
    no change row; a second call with a different `cli_model` records a
    change row (`old_model` = the first call's, `new_model` = this one's) —
    `fleet-families`' own `_write_family`, reused rather than restated."""
    now = now if now is not None else time.time()
    con = fam_mod.connect_db(str(db_path))
    try:
        fam_mod._write_family(con, family, cli_model, "2.1.301",
                              "/usr/bin/claude", None, None, "cli", now)
        con.commit()
    finally:
        con.close()


# --------------------------------------------------------------- D1, DoD 1-4


def test_with_no_families_table_every_follower_keeps_its_seed(orch):
    for name, (family, seed) in FOLLOWERS.items():
        r = orch.RUNNERS[name]
        assert r.follows == family
        assert r.model == seed
        assert r.argv[r.argv.index("--model") + 1] == seed


def test_fable_in_force_moves_sub_fable_model_and_argv(tmp_path, monkeypatch, fam):
    db = tmp_path / "fleet.db"
    _seed_family(fam, db, "fable", "claude-fable-5-2")
    orch = _load("orchestrator", "orch_fable_forced")
    r = orch.RUNNERS["sub-fable"]
    assert r.model == "claude-fable-5-2"
    assert r.argv[r.argv.index("--model") + 1] == "claude-fable-5-2"


def test_sonnet_in_force_moves_every_sonnet_follower(tmp_path, monkeypatch, fam):
    db = tmp_path / "fleet.db"
    _seed_family(fam, db, "sonnet", "claude-sonnet-5-5")
    orch = _load("orchestrator", "orch_sonnet_forced")
    for name in ("sub-sonnet", "sub-sonnet-5", "api-sonnet"):
        r = orch.RUNNERS[name]
        assert r.model == "claude-sonnet-5-5"
        assert r.argv[r.argv.index("--model") + 1] == "claude-sonnet-5-5"


@pytest.mark.parametrize("db_state", ["missing", "directory", "wrong-columns"])
def test_a_broken_fleet_db_still_imports_and_gives_seeds(tmp_path, monkeypatch, db_state):
    db = tmp_path / "fleet.db"
    if db_state == "directory":
        db.mkdir()
    elif db_state == "wrong-columns":
        import sqlite3
        con = sqlite3.connect(str(db))
        con.execute("CREATE TABLE claude_family (nope TEXT)")
        con.execute("CREATE TABLE claude_family_change (nope TEXT)")
        con.commit()
        con.close()
    # "missing": nothing written at all.
    monkeypatch.setenv("FLEET_DB", str(db))
    orch = _load("orchestrator", f"orch_broken_{db_state}")
    for name, (family, seed) in FOLLOWERS.items():
        r = orch.RUNNERS[name]
        assert r.model == seed


# ----------------------------------------------------------- D2, DoD 5-7


def test_an_uncatalogued_version_is_judged_as_its_catalogued_predecessor(
        tmp_path, monkeypatch, fam, fm):
    db = tmp_path / "fleet.db"
    _seed_family(fam, db, "fable", "claude-fable-5-1")
    _seed_family(fam, db, "fable", "claude-fable-5-3")  # records the change row
    orch = _load("orchestrator", "orch_fable_uncatalogued")
    r = orch.RUNNERS["sub-fable"]
    assert r.model == "claude-fable-5-3"
    cat = fm.load_catalog()
    assert "claude-fable-5-3" not in cat["models"]

    assert fm.tier_of_runner(r) == "complex"

    result = fm.tiers()
    complex_entries = {e["runner"]: e for e in
                       next(m for m in result["tiers"]["complex"]
                            if m["model"] == "claude-fable-5-1")["runners"]
                       if isinstance(e, dict)}
    assert complex_entries["sub-fable"]["as"] == "claude-fable-5-1"
    assert all(u["runner"] != "sub-fable" for u in result["unclassified"])

    pol = {"v": 2,
          "repo_groups": {"r": {"repos": ["operator/x"]}},
          "deny": [{"positions": ["implementer"], "models": "class-complex",
                   "repos": "r", "covers": "change", "why": "x"}]}
    rules = fm.matching_rules("sub-fable", "implementer", "operator/x",
                              runner=r, pol=pol, cat=cat)
    assert len(rules) == 1


def test_with_no_catalogued_predecessor_behaviour_is_unchanged(tmp_path, monkeypatch, fam, fm):
    db = tmp_path / "fleet.db"
    _seed_family(fam, db, "fable", "claude-fable-9-9")  # first fill: no change row
    orch = _load("orchestrator", "orch_fable_no_predecessor")
    r = orch.RUNNERS["sub-fable"]
    assert r.model == "claude-fable-9-9"
    assert fm.tier_of_runner(r) is None
    result = fm.tiers()
    assert {"runner": "sub-fable", "model": "claude-fable-9-9"} in result["unclassified"]
    cat = fm.load_catalog()
    # a member of every group (plan 0198 D4), never weakened by this plan
    for group in cat["groups"]:
        assert fm._model_in_catalog_group(cat, group, "claude-fable-9-9")


def test_a_non_claude_runner_is_never_walked(fm, monkeypatch):
    orch = fm._load_orchestrator()
    # Every runner in today's vendored catalog happens to be a catalog
    # member (if not a tier member) — this plan's rule is about `follows`,
    # not about today's catalog contents, so a synthetic uncatalogued id on
    # a non-Claude runner proves it regardless of catalog drift.
    base = orch.RUNNERS["sub-codex"]
    r = base._replace(name="stub-no-follows", model="not-a-catalogued-id")
    assert r.follows == ""
    cat = fm.load_catalog()
    assert r.model not in cat["models"]

    def _boom():
        raise AssertionError("a runner with no `follows` must never be walked")
    monkeypatch.setattr(fm, "_load_families", _boom)
    eff_id, predecessor = fm._effective_catalog_id(r, cat)
    assert eff_id == r.model
    assert predecessor is None


# --------------------------------------------------------------- D3, DoD 9


def test_mopsus_sweep_with_a_failing_families_refresh_still_completes_and_logs(
        tmp_path, monkeypatch, mp):
    calls = []

    def _run_in_process(payload_json, db=None, lock=None, command=None):
        # The same in-process substitution test_mopsus_review_drain.py uses
        # for `_try_start_locked`, so "detached" does not hide the outcome
        # from this test.
        calls.append((lock, command))
        fd_path = tmp_path / "lockfd"
        fd_path.touch()
        import os
        fd = os.open(str(fd_path), os.O_RDWR)
        mp._cmd_families_refresh_run([str(fd), payload_json, str(db) if db else ""])
        return True

    monkeypatch.setattr(mp, "_try_start_locked", _run_in_process)
    # `fleet-families` is not at this BIN — "a missing program" (D3).
    monkeypatch.setattr(mp, "BIN", tmp_path / "no-such-bin")

    rc = mp.sweep(db=str(tmp_path / "dispatch.db"))
    assert rc == (0, 0)
    assert calls and calls[0][1] == "_families-refresh-run"

    log_path = tmp_path / ".fleet" / "mopsus" / "families-refresh.log"
    assert log_path.exists()
    assert "fleet-families refresh" in log_path.read_text()


def test_families_refresh_child_gets_no_path_by_default(
        tmp_path, monkeypatch, mp):
    """`tests/test_stop_scenarios.py` runs mopsus's real `sweep()` with a
    scripted `claude` stand-in prepended to its own `PATH` (for an unrelated
    subprocess, the orchestrator's implementer runner), and every other
    unstubbed `sweep()` call in this suite inherits whatever real `PATH` the
    test runner itself has — which, on a host with Claude Code installed,
    resolves a real, logged-in `claude`. The refresh child must see neither:
    with `FLEET_FAMILIES_CLAUDE_PATH` unset, it gets no `PATH` at all, so
    `fleet-families` finds nothing, on this host or any other."""
    import os
    stand_in = tmp_path / "stand-in"
    stand_in.mkdir()
    monkeypatch.setenv("PATH", f"{stand_in}{os.pathsep}/usr/bin")
    monkeypatch.delenv("FLEET_FAMILIES_CLAUDE_PATH", raising=False)

    captured = {}

    def _fake_run(argv, capture_output, text, env, timeout):
        captured["env"] = env

        class _Result:
            returncode = 0
            stderr = ""
        return _Result()

    monkeypatch.setattr(mp.subprocess, "run", _fake_run)

    fd_path = tmp_path / "lockfd"
    fd_path.touch()
    fd = os.open(str(fd_path), os.O_RDWR)
    mp._cmd_families_refresh_run([str(fd), "", ""])

    assert "PATH" not in captured["env"]


def test_families_refresh_child_gets_the_configured_path_when_set(
        tmp_path, monkeypatch, mp):
    """The owner's one override, read fresh every refresh — not guessed."""
    import os
    stand_in = tmp_path / "stand-in"
    stand_in.mkdir()
    monkeypatch.setenv("PATH", f"{stand_in}{os.pathsep}/usr/bin")
    fixed = f"/opt/homebrew/bin{os.pathsep}/usr/local/bin"
    monkeypatch.setenv("FLEET_FAMILIES_CLAUDE_PATH", fixed)

    captured = {}

    def _fake_run(argv, capture_output, text, env, timeout):
        captured["env"] = env

        class _Result:
            returncode = 0
            stderr = ""
        return _Result()

    monkeypatch.setattr(mp.subprocess, "run", _fake_run)

    fd_path = tmp_path / "lockfd"
    fd_path.touch()
    fd = os.open(str(fd_path), os.O_RDWR)
    mp._cmd_families_refresh_run([str(fd), "", ""])

    assert captured["env"]["PATH"] == fixed
    assert str(stand_in) not in captured["env"]["PATH"].split(os.pathsep)

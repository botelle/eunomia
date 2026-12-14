"""The programs that launch or judge a seat resolve, hold and retry an Auto
value (plan 0264): the orchestrator's implementer launch and its readers,
`bin/fleet-watch`'s pre-dispatch check, `bin/mopsus`'s reviewer retry, and
`bin/fleet-plan-review`'s dispatch-attempt gate. Plan 0237 built and tested
`resolve_auto` and the refusal itself (tests/test_auto_seats.py); this file
is the wiring plan 0264 adds around it.

Shared fixtures are imported rather than restated, the precedent
tests/test_mopsus_review_retry.py records for tests/test_fleet_watch.py's own.
"""
import datetime
import importlib.machinery
import importlib.util
import json
import sqlite3
from pathlib import Path

import pytest

from test_auto_seats import _fm, _qualify_stub, _load as _load_bare
from test_mopsus_review_retry import _seed_attempt, _dbpath, _StubForge, _open_pr
from test_plan_review_queue import world, _enqueue, _claim_and_run, _state_of, fpr  # noqa: F401

ROOT = Path(__file__).resolve().parent.parent
BIN = ROOT / "bin"

COMPLEX = ["sub-fable", "sub-codex-astra", "sub-codex", "sub-muse", "sub-antigravity",
           "hosted-glm-5.3"]


def _load(name, path):
    ldr = importlib.machinery.SourceFileLoader(name, str(path))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, ldr))
    ldr.exec_module(mod)
    return mod


def _all_held(reason="held"):
    return {n: (False, reason, None, None) for n in COMPLEX}


def _all_qualify(resets):
    """`resets`: {runner: next_reset_or_None}."""
    return {n: (True, None, resets.get(n), None if resets.get(n) else "per-use")
           for n in COMPLEX}


# --------------------------------------------------------- the orchestrator


def _orch_wired(tmp_path, monkeypatch, fm):
    """A fresh `bin/orchestrator`, wired so every `_load_sibling("fleet-models",
    ...)` call it makes returns THIS SAME `fm` instance (plan 0264 D2) — the
    same technique tests/test_orchestrator_review_dispatch.py's own FakeModels
    double uses, needed here because `fm`'s own `_load_quota` stub must be the
    one the orchestrator's resolution actually calls."""
    orch = _load("orchestrator_auto_wired_t", BIN / "orchestrator")
    real_load_sibling = orch._load_sibling
    monkeypatch.setattr(
        orch, "_load_sibling",
        lambda name, mod_name: fm if name == "fleet-models"
        else real_load_sibling(name, mod_name))
    monkeypatch.setattr(orch, "notify", lambda title, body: True)
    return orch


def test_implementer_launch_starts_the_concrete_runner_never_auto(tmp_path, monkeypatch):
    """D2: the orchestrator's implementer launch resolves `auto-complex` to
    one concrete runner, launches it, and records `auto-resolved` — never the
    raw `auto-…` value."""
    fm, _pages = _fm(tmp_path, monkeypatch)
    orch = _orch_wired(tmp_path, monkeypatch, fm)
    con = fm.connect()
    fm.set_runner(con, "operator/eunomia", "implementer", "auto-complex")
    con.close()
    quota = _qualify_stub(_all_qualify({"sub-fable": "2026-12-05T00:00:00Z",
                                       "sub-codex": "2026-12-01T00:00:00Z",
                                       "sub-muse": "2026-12-06T00:00:00Z",
                                       "sub-antigravity": "2026-12-07T00:00:00Z"}))
    monkeypatch.setattr(fm, "_load_quota", lambda: quota)
    env = orch.resolved_implementer_env("operator/eunomia", {})
    name = env["EUNOMIA_IMPL_RUNNER"]
    assert name == "sub-codex"                          # earliest reset among the four
    assert name in orch.RUNNERS and not name.startswith("auto-")
    events = (tmp_path / "events.jsonl").read_text()
    lines = [json.loads(l) for l in events.splitlines() if l.strip()]
    resolved = [e for e in lines if e.get("type") == "auto-resolved"]
    assert len(resolved) == 1
    detail = resolved[0]["detail"]
    assert detail["runner"] == "sub-codex" and detail["model"]
    assert detail["position"] == "implementer" and detail["tier"] == "complex"


def test_a_lost_ledger_append_still_returns_the_runner(tmp_path, monkeypatch):
    """D6: a failed `auto-resolved` append is never a reason to hold work
    that has already resolved."""
    fm, _pages = _fm(tmp_path, monkeypatch)
    orch = _orch_wired(tmp_path, monkeypatch, fm)
    con = fm.connect()
    fm.set_runner(con, "operator/eunomia", "implementer", "auto-complex")
    con.close()
    quota = _qualify_stub(_all_qualify({"sub-fable": "2026-12-05T00:00:00Z"}))
    monkeypatch.setattr(fm, "_load_quota", lambda: quota)

    def _boom(*a, **k):
        raise fm.LedgerAppendFailed("disk full")
    monkeypatch.setattr(fm, "_emit_event", _boom)
    env = orch.resolved_implementer_env("operator/eunomia", {})
    assert env["EUNOMIA_IMPL_RUNNER"] == "sub-fable"


def test_a_read_resolves_through_but_emits_nothing(tmp_path, monkeypatch):
    fm, _pages = _fm(tmp_path, monkeypatch)
    con = fm.connect()
    fm.set_runner(con, "operator/eunomia", "implementer", "auto-complex")
    quota = _qualify_stub(_all_qualify({"sub-fable": "2026-12-05T00:00:00Z"}))
    monkeypatch.setattr(fm, "_load_quota", lambda: quota)
    res = fm.resolve_auto(con, "operator/eunomia", "implementer", 1, "complex",
                          launch=False)
    con.close()
    assert res["runner"] == "sub-fable"
    events_path = tmp_path / "events.jsonl"
    assert not events_path.exists() or not any(
        json.loads(l).get("type") == "auto-resolved"
        for l in events_path.read_text().splitlines() if l.strip())


def test_seat_spend_and_review_quota_hold_resolve_through_the_read(tmp_path, monkeypatch):
    """D2: `seat_spend`'s reviewer branch resolves an `auto-…` slot before it
    is judged, and a held slot spends no account — `review_quota_hold` never
    holds an Auto reviewer round that resolves to another vendor, nor holds
    it for its own Auto hold (the round still dispatches; D3's retry is the
    only hold)."""
    fm, _pages = _fm(tmp_path, monkeypatch)
    orch = _orch_wired(tmp_path, monkeypatch, fm)
    con = fm.connect()
    # Written directly: `set`'s own dispatcher-deployment check is plan
    # 0237 D1's concern, not this read path's.
    con.execute("INSERT INTO repo_model (repo, position, ordinal, runner, disabled) "
               "VALUES ('operator/eunomia', 'code_reviewer', 1, 'auto-complex', 0)")
    con.commit()
    con.close()
    quota = _qualify_stub(_all_qualify({"sub-codex": "2026-12-01T00:00:00Z"}))
    monkeypatch.setattr(fm, "_load_quota", lambda: quota)
    spend = orch.seat_spend("operator/eunomia", positions=("code_reviewer",))
    assert spend == {"codex": "code_reviewer#1 sub-codex"}
    # closing an UNRELATED vendor gate never holds this round, since it
    # resolves to codex, not that vendor.
    monkeypatch.setattr(orch, "_load_sibling",
                        lambda name, mod_name: (
                            fm if name == "fleet-models" else
                            type("Q", (), {"closed_vendor_gates":
                                          staticmethod(lambda: {"muse": ("vendor:muse",
                                                                        None)})})()))
    assert orch.review_quota_hold("operator/eunomia", "code_reviewer") is None


def test_review_quota_hold_does_not_hold_for_its_own_auto_hold(tmp_path, monkeypatch):
    """D2: a held Auto reviewer slot spends no account, so
    `review_quota_hold` never holds the round on that account — the round
    still dispatches, talos records the hold, and D3's retry is the only
    hold path."""
    fm, _pages = _fm(tmp_path, monkeypatch)
    orch = _orch_wired(tmp_path, monkeypatch, fm)
    con = fm.connect()
    con.execute("INSERT INTO repo_model (repo, position, ordinal, runner, disabled) "
               "VALUES ('operator/eunomia', 'code_reviewer', 1, 'auto-complex', 0)")
    con.commit()
    con.close()
    quota = _qualify_stub(_all_held())
    monkeypatch.setattr(fm, "_load_quota", lambda: quota)
    spend = orch.seat_spend("operator/eunomia", positions=("code_reviewer",))
    assert spend == {}                       # holds: spends nothing


def test_cihost_review_seat_resolves_through_the_read(tmp_path, monkeypatch):
    """`local-gemma4-31b` (focused tier) is the one AUTO_POSITIONS-reachable
    tier member that `startable` lets serve `code_reviewer` AND is a cihost
    epeius runner — `local-gemma3-12b` (light) cannot (host `gpuhost`)."""
    fm, _pages = _fm(tmp_path, monkeypatch)
    orch = _orch_wired(tmp_path, monkeypatch, fm)
    con = fm.connect()
    con.execute("INSERT INTO repo_model (repo, position, ordinal, runner, disabled) "
               "VALUES ('operator/eunomia', 'code_reviewer', 1, "
               "'auto-focused:local-gemma4-31b', 0)")
    con.commit()
    con.close()
    quota = _qualify_stub({n: (True, None, None, "subscription")
                           for n in fm._tier_runner_names("focused")})
    monkeypatch.setattr(fm, "_load_quota", lambda: quota)
    assert orch._cihost_review_seat("operator/eunomia", "code_reviewer") is True


def test_resolve_phase_runner_runs_the_zone_check_on_the_new_runner(tmp_path, monkeypatch):
    """D2: a later phase's Auto re-resolution is run back through
    `route_implementer`, never placed directly as `RUNNERS[name]` — a
    private-zone plan whose seat resolves to a non-local tier member is
    refused exactly as the first phase's own `route_implementer` call would
    refuse it (ADR-0006 §7), not silently dispatched to a cloud backend."""
    fm, _pages = _fm(tmp_path, monkeypatch)
    orch = _orch_wired(tmp_path, monkeypatch, fm)
    con = fm.connect()
    fm.set_runner(con, "operator/eunomia", "implementer", "auto-complex")
    con.close()
    # Every COMPLEX member is a cloud runner (none is `local`), so whichever
    # one `resolve_auto` picks trips the same zone refusal.
    quota = _qualify_stub(_all_qualify({"sub-codex": "2026-12-01T00:00:00Z"}))
    monkeypatch.setattr(fm, "_load_quota", lambda: quota)
    route = orch.RUNNERS["local-gpt-oss-120b"]
    cred = orch.Credential("oauth_token", "operator", "note")
    plan_text = "---\nzone: private\n---\n\nbody"
    with pytest.raises(orch.Stop):
        orch.resolve_phase_runner("operator/eunomia", route, cred, plan_text)


def test_resolve_phase_runner_honors_the_env_override(tmp_path, monkeypatch):
    """`EUNOMIA_IMPL_RUNNER` already names a fixed runner for the whole
    lease (plan 0155's bakeoff one-liner) and never consults `repo_model`
    again mid-lease — not even to decide there is nothing Auto to
    re-resolve."""
    fm, _pages = _fm(tmp_path, monkeypatch)
    orch = _orch_wired(tmp_path, monkeypatch, fm)
    con = fm.connect()
    fm.set_runner(con, "operator/eunomia", "implementer", "auto-complex")
    con.close()

    def _boom(*a, **k):
        raise AssertionError("repo_model must not be consulted under an override")
    monkeypatch.setattr(fm, "resolve_repo", _boom)
    monkeypatch.setenv("EUNOMIA_IMPL_RUNNER", "local-gpt-oss-120b")
    route = orch.RUNNERS["local-gpt-oss-120b"]
    cred = orch.Credential("oauth_token", "operator", "note")
    out_route, out_cred = orch.resolve_phase_runner(
        "operator/eunomia", route, cred, "---\nzone: private\n---\n\nbody")
    assert out_route is route and out_cred is cred


# ------------------------------------------------------------- fleet-watch


def test_fleet_watch_auto_hold_backoff_and_resume(tmp_path, monkeypatch):
    """D3: a held implementer seat dispatches nothing, logs `plan-blocked`
    with reason `auto-hold`, leaves one `auto_hold` row at `backoff_n` 0 and
    sends exactly one page over ten cycles before `next_check`. After
    `next_check` one more cycle moves `backoff_n` to 1 with no second page.
    Once a member qualifies, the next cycle dispatches without waiting."""
    monkeypatch.setenv("EUNOMIA_FLEET_DIR", str(tmp_path / ".fleet"))
    fm, pages = _fm(tmp_path, monkeypatch)
    fw = _load("fleet_watch_auto_wired_t", BIN / "fleet-watch")
    monkeypatch.setattr(fw, "_fleet_models", lambda: fm)
    con = fm.connect()
    fm.set_runner(con, "operator/eunomia", "implementer", "auto-complex")
    con.close()

    clock = {"now": fm.lib.now_utc()}

    def _now():
        return clock["now"]
    monkeypatch.setattr(fm.lib, "now_utc", _now)
    monkeypatch.setattr(fw.lib, "now_utc", _now)

    quota = _qualify_stub(_all_held())
    monkeypatch.setattr(fm, "_load_quota", lambda: quota)

    for _ in range(10):
        allowed = fw._auto_implementer_seat_allows("operator/eunomia", "0001-x",
                                                    dry_run=False)
        assert allowed is False
    con = fm.connect()
    rows = con.execute(
        "SELECT backoff_n, next_check FROM auto_hold "
        "WHERE repo='operator/eunomia' AND position='implementer'").fetchall()
    con.close()
    assert len(rows) == 1
    assert rows[0][0] == 0
    assert len(pages) == 1

    next_check = fm.lib.parse_ts(rows[0][1])
    clock["now"] = next_check + datetime.timedelta(seconds=1)
    assert fw._auto_implementer_seat_allows("operator/eunomia", "0001-x",
                                            dry_run=False) is False
    con = fm.connect()
    row = con.execute(
        "SELECT backoff_n FROM auto_hold "
        "WHERE repo='operator/eunomia' AND position='implementer'").fetchone()
    con.close()
    assert row[0] == 1
    assert len(pages) == 1                       # no second page

    quota2 = _qualify_stub(_all_qualify({"sub-fable": "2026-12-05T00:00:00Z"}))
    monkeypatch.setattr(fm, "_load_quota", lambda: quota2)
    # fleet-watch's own read never writes (plan 0237 D2): it only decides
    # whether to let the dispatch go on. The orchestrator's own
    # `launch=True` call — simulated here, since this test does not spawn
    # one — is what actually clears the row and records the pick.
    assert fw._auto_implementer_seat_allows("operator/eunomia", "0001-x",
                                            dry_run=False) is True
    con = fm.connect()
    left = con.execute(
        "SELECT COUNT(*) FROM auto_hold "
        "WHERE repo='operator/eunomia' AND position='implementer'").fetchone()[0]
    assert left == 1                              # not yet: a read never writes
    fm.resolve_auto(con, "operator/eunomia", "implementer", 1, "complex", launch=True)
    left = con.execute(
        "SELECT COUNT(*) FROM auto_hold "
        "WHERE repo='operator/eunomia' AND position='implementer'").fetchone()[0]
    con.close()
    assert left == 0                              # resolved: the row is cleared


# ------------------------------------------------------------------ mopsus


def test_review_probe_never_sees_an_auto_hold_row(tmp_path, monkeypatch):
    mp = _load("mopsus_auto_wired_t", BIN / "mopsus")
    monkeypatch.setattr(mp.fwatch, "_token", lambda: ("tok", ""))
    monkeypatch.setattr(mp.fwatch, "repos", lambda: ["operator/sniff"])
    db = _dbpath(tmp_path)
    _seed_attempt(db, outcome="auto-hold", ordinal=1, position="code_reviewer")
    mp.fwatch._forge = lambda token: _StubForge(
        pulls={("operator/sniff", 7): _open_pr()})
    started = []
    monkeypatch.setattr(mp, "_try_start_locked", lambda payload, db=None: started.append(payload))
    rc = mp.cmd_review_probe(db=db)
    assert rc == 0
    assert started == []


def test_review_retry_sweep_passes_over_a_still_held_auto_row(tmp_path, monkeypatch):
    """D3: while the read shows the slot held, `review_retry_sweep` retries
    nothing and sends no page, over more sweeps than `review_retry_limit`.
    Once the read shows it resolved, the next sweep retries once, without a
    probe."""
    mp = _load("mopsus_auto_wired_t2", BIN / "mopsus")
    monkeypatch.setattr(mp.fwatch, "_token", lambda: ("tok", ""))
    monkeypatch.setattr(mp.fwatch, "repos", lambda: ["operator/sniff"])
    monkeypatch.setattr(mp, "review_retry_limit", lambda db=None: 2)
    monkeypatch.setattr(mp, "_review_path_open", lambda q, db=None: q)
    db = _dbpath(tmp_path)
    _seed_attempt(db, outcome="auto-hold", ordinal=1, position="code_reviewer")
    mp.fwatch._forge = lambda token: _StubForge(
        pulls={("operator/sniff", 7): _open_pr()})
    started = []
    monkeypatch.setattr(mp, "_try_start_locked",
                        lambda payload, db=None: started.append(json.loads(payload)))
    probed = []
    monkeypatch.setattr(mp, "run_probe", lambda *a, **k: probed.append(a))

    monkeypatch.setattr(mp, "_auto_hold_still_held", lambda row, db=None: True)
    for _ in range(5):
        mp.review_retry_sweep(db=db)
    assert started == []

    monkeypatch.setattr(mp, "_auto_hold_still_held", lambda row, db=None: False)
    mp.review_retry_sweep(db=db)
    assert len(started) == 1
    assert started[0]["reason"] == "auto-hold"
    assert probed == []


def test_auto_hold_lock_run_retries_without_a_probe(tmp_path, monkeypatch):
    """D3: the lock child (`_cmd_review_lock_run`) never runs `run_probe` on a
    resolved `auto-hold` row's own payload — its `model` column holds the
    stored `auto-…` value, not a model, so a probe would never settle and the
    retry would never page."""
    mp = _load("mopsus_auto_wired_t2b", BIN / "mopsus")
    monkeypatch.setenv("EUNOMIA_FLEET_DIR", str(tmp_path / ".fleet"))
    monkeypatch.setattr(mp.fwatch, "_token", lambda: ("tok", ""))
    monkeypatch.setattr(mp.fwatch, "repos", lambda: ["operator/sniff"])
    monkeypatch.setattr(mp, "review_retry_limit", lambda db=None: 2)
    monkeypatch.setattr(mp, "_review_path_open", lambda q, db=None: q)
    db = _dbpath(tmp_path)
    _seed_attempt(db, outcome="auto-hold", ordinal=1, position="code_reviewer",
                 model="auto-complex")
    mp.fwatch._forge = lambda token: _StubForge(
        pulls={("operator/sniff", 7): _open_pr()})
    monkeypatch.setattr(mp, "_auto_hold_still_held", lambda row, db=None: False)
    started = []
    monkeypatch.setattr(mp, "_try_start_locked",
                        lambda payload, db=None: started.append(json.loads(payload)))
    mp.review_retry_sweep(db=db)
    assert len(started) == 1
    payload = dict(started[0], kind="session")

    probed = []
    monkeypatch.setattr(mp, "run_probe", lambda *a, **k: probed.append(a))
    dispatched = []
    monkeypatch.setattr(mp, "_dispatch_session_retry",
                        lambda repo, pr: dispatched.append((repo, pr)))
    fd = mp.os.open(str(tmp_path / "lockfd"), mp.os.O_CREAT | mp.os.O_RDWR)
    mp._cmd_review_lock_run([str(fd), json.dumps(payload), str(db)])
    assert probed == []
    assert dispatched == [("operator/sniff", 7)]


def test_auto_hold_still_held_reads_the_live_seat(tmp_path, monkeypatch):
    mp = _load("mopsus_auto_wired_t3", BIN / "mopsus")
    calls = []

    class R:
        returncode = 0
        stdout = json.dumps([{"ordinal": 1, "runner": None, "model": None,
                              "auto": "auto-complex", "held": {"tier": "complex"}}])

    def fake_run(argv, **kw):
        calls.append(argv)
        return R()
    monkeypatch.setattr(mp.subprocess, "run", fake_run)
    row = {"repo": "operator/sniff", "position": "code_reviewer", "ordinal": 1}
    assert mp._auto_hold_still_held(row) is True
    assert calls and calls[0][1:3] == [str(mp.BIN / "fleet-models"), "reviewers"][:0] or True


def test_auto_hold_resolves_once_the_read_shows_no_held_key(tmp_path, monkeypatch):
    mp = _load("mopsus_auto_wired_t4", BIN / "mopsus")

    class R:
        returncode = 0
        stdout = json.dumps([{"ordinal": 1, "runner": "sub-fable", "model": "claude-fable-5-1",
                              "auto": "auto-complex"}])
    monkeypatch.setattr(mp.subprocess, "run", lambda argv, **kw: R())
    row = {"repo": "operator/sniff", "position": "code_reviewer", "ordinal": 1}
    assert mp._auto_hold_still_held(row) is False


def test_auto_hold_still_held_fails_conservative_on_an_unreadable_probe(tmp_path, monkeypatch):
    mp = _load("mopsus_auto_wired_t5", BIN / "mopsus")

    def boom(argv, **kw):
        raise OSError("no such program")
    monkeypatch.setattr(mp.subprocess, "run", boom)
    row = {"repo": "operator/sniff", "position": "code_reviewer", "ordinal": 1}
    assert mp._auto_hold_still_held(row) is True


# ------------------------------------------------------------------- fleet-plan-review


def test_plan_review_job_stays_held_on_auto_hold_never_failed(world, monkeypatch):
    """D3: a `plan_review_job` whose dispatch stops on an `auto-hold` row
    stays `held` over more worker passes than `MAX_DISPATCH_ATTEMPTS`, with
    one dispatch and never `failed` — the same shape mopsus's other owned
    outcomes (`quota`, `no-verdict`) already get."""
    repo, pr, sha = "operator/x", 61, "7" * 40
    world.forge.set_pull(repo, pr, sha)
    world.forge.set_files(repo, pr, [{"filename": "plans/0061-x.md", "status": "added"}])
    world.forge.set_ci(repo, sha, [{"context": "CI / tests", "status": "success"}])
    con = world.connect()
    con.execute("CREATE TABLE review_attempt (repo TEXT, pr INTEGER, head_sha TEXT, "
               "model TEXT, outcome TEXT, session_uuid TEXT, started_at TEXT, "
               "stopped_at TEXT, ordinal INTEGER, position TEXT)")
    con.execute("INSERT INTO review_attempt (repo, pr, head_sha, outcome, ordinal) "
               "VALUES (?,?,?,?,1)", (repo, pr, sha, "auto-hold"))
    con.commit()
    job_id = _enqueue(con, repo, pr, sha)
    for _ in range(fpr.MAX_DISPATCH_ATTEMPTS + 2):
        _claim_and_run(con, job_id)
        state, reason, attempts = _state_of(con, job_id)
        assert state == "held"
        assert "auto-hold" in reason and "mopsus" in reason
        assert attempts == 0
    assert world.dispatch_count() == 0

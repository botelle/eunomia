"""Plan 0320 D4/D6: mopsus takes slots in the same pools as the review queue.

The queue half is `test_review_queue_vendor_pools`'s world (real slot files, real
`fleet-plan-review` check step, a fake dispatcher that blocks); the mopsus half is
the real `bin/mopsus` of that same world, with `subprocess.Popen` stood in so a
"child" is a set of duplicated fds held by the test.
"""
import json
import os
import sqlite3

import pytest

from test_mopsus_review_drain import mp, w  # noqa: F401  (fixtures)
from test_plan_review_queue import world  # noqa: F401  (fixture)
from test_review_queue_every_pr import stage  # noqa: F401  (fixture)
from test_review_queue_vendor_pools import _release, pools  # noqa: F401  (fixtures)

BOTH = "operator/both"


def _payload(repo=BOTH, position="code_reviewer", **kw):
    p = {"model": "claude-opus-5-5", "repo": repo, "pr": 7, "head": "deadbeef",
         "kind": "session", "plan_id": None, "lease": None, "limit": 2,
         "reason": None, "ordinal": 1, "position": position}
    p.update(kw)
    return json.dumps(p)


class _Children:
    """`subprocess.Popen`, stood in: every fd passed is duplicated and kept, as
    the child would hold it."""

    def __init__(self, mop, monkeypatch):
        self.started = []                       # (argv, [fd, ...])
        monkeypatch.setattr(mop.subprocess, "Popen", self._popen)

    def _popen(self, argv, pass_fds=(), **kw):
        self.started.append((argv, [os.dup(fd) for fd in pass_fds]))

    def fds(self, n=-1):
        return self.started[n][1]

    def close(self):
        for _argv, fds in self.started:
            for fd in fds:
                try:
                    os.close(fd)
                except OSError:
                    pass


@pytest.fixture
def mop(pools, monkeypatch):                                            # noqa: F811
    pools.repos()
    m = pools.stage.mopsus
    m.children = _Children(m, monkeypatch)
    m.db = str(pools.world.db)
    yield m
    m.children.close()


def _sweep(m, fn, *a, **k):
    m._slot_begin_sweep()
    try:
        return fn(*a, **k)
    finally:
        m._slot_end_sweep()


# ------------------------------------------------------------------ sharing

def test_a_codex_retry_waits_while_the_queue_holds_every_codex_slot(pools, mop):
    pools.gate.clear()
    for pr in (1, 2, 3):
        pools.job("operator/cx", pr)
    pools.run_pass()
    pools.until("three dispatches", lambda: len(pools.running) == 3)
    started = _sweep(mop, mop._try_start_locked, _payload("operator/cx"), mop.db)
    assert started is False and mop.children.started == []
    marker = json.loads(mop.reviewslots.slot_wanted_path().read_text())
    assert marker["pools"] == ["codex"] and "a review retry" in marker["waiting"]
    pools.idle()


def test_a_claude_retry_starts_while_the_codex_pool_is_full(pools, mop):
    pools.fill("codex")
    started = _sweep(mop, mop._try_start_locked, _payload("operator/cl"), mop.db)
    assert started is True
    assert len(mop.children.fds()) == 2          # the claude slot and the row's guard
    assert pools.rs.free("claude") == 2
    assert not mop.reviewslots.slot_wanted_path().exists()


def test_the_child_receives_every_fd_and_releases_all_of_them_on_exit(pools, mop, monkeypatch):
    assert _sweep(mop, mop._try_start_locked, _payload(BOTH), mop.db) is True
    argv, fds = mop.children.started[0]
    assert len(fds) == 3 and mop.reviewslots.review_slot_wanted() is False   # two slots + row guard
    assert (pools.rs.free("claude"), pools.rs.free("codex")) == (2, 2)   # held by the child
    assert argv[argv.index("_review-lock-run") + 1].count(",") == 2    # two slots and the row guard
    monkeypatch.setattr(mop, "run_probe", lambda model, db=None, **k: "limit")
    mop._cmd_review_lock_run([",".join(map(str, fds)), _payload(BOTH), mop.db])
    assert (pools.rs.free("claude"), pools.rs.free("codex")) == (3, 3)
    mop.children.started.clear()


def test_a_retrys_child_holds_its_full_set_and_takes_nothing_more(pools, mop, monkeypatch):
    _sweep(mop, mop._try_start_locked, _payload(BOTH), mop.db)
    _argv, fds = mop.children.started[0]
    assert len(fds) == 3                      # both slots and the row guard, from the start
    taken = []
    monkeypatch.setattr(mop.reviewslots, "acquire",
                        lambda *a, **k: taken.append(a) or pytest.fail("child took a slot"))
    attempts = []
    monkeypatch.setattr(mop, "run_probe", lambda model, db=None, **k: "reset")
    monkeypatch.setattr(mop, "_attempt_retry", lambda payload, db=None: attempts.append(payload))
    monkeypatch.setattr(mop.fquota, "model_scope", lambda model: None)
    mop._cmd_review_lock_run([",".join(map(str, fds)), _payload(BOTH), mop.db])
    assert len(attempts) == 1 and taken == []     # the probe and the retry ran under the set
    assert pools.rs.free("claude") == 3


# -------------------------------------------- one child per retry row

def test_a_second_sweep_starts_no_duplicate_child_for_a_row_whose_child_still_runs(pools, mop):
    pools.size(claude=3)
    assert _sweep(mop, mop._try_start_locked, _payload("operator/cl"), mop.db) is True
    assert _sweep(mop, mop._try_start_locked, _payload("operator/cl"), mop.db) is False
    assert len(mop.children.started) == 1
    assert pools.rs.free("claude") == 2                       # and it took no second slot
    assert not mop.reviewslots.slot_wanted_path().exists()    # in flight is not a pool wait
    # another row is its own work
    assert _sweep(mop, mop._try_start_locked, _payload("operator/cl", pr=8), mop.db) is True
    # once the first child exits the row can start again
    mop.children.close()
    mop.children.started.clear()
    assert _sweep(mop, mop._try_start_locked, _payload("operator/cl"), mop.db) is True


def test_the_marker_names_every_pool_a_missed_retry_needs_even_when_a_child_started(pools, mop):
    pools.size(claude=1, codex=1)
    pools.fill("claude")
    mop._slot_begin_sweep()
    assert mop._try_start_locked(_payload("operator/cx", pr=1), mop.db) is True     # codex child
    assert mop._try_start_locked(_payload(BOTH, pr=2), mop.db) is False            # needs both
    mop._slot_end_sweep()
    assert json.loads(mop.reviewslots.slot_wanted_path().read_text())["pools"] \
        == ["claude", "codex"]


# ------------------------------------------------------------------- probes

def test_a_model_gate_probe_takes_one_claude_slot(pools, mop):
    started = _sweep(mop, mop._try_start_locked,
                     json.dumps({"model": "claude-opus-5-5", "gate": "model:opus"}), mop.db)
    assert started is True and len(mop.children.fds()) == 1
    assert pools.rs.free("claude") == 2 and pools.rs.free("codex") == 3


def test_a_reset_probe_runs_behind_its_own_closed_gate(pools, mop, monkeypatch):
    monkeypatch.setattr(mop.fquota, "closed_gates", lambda db=None: [{"scope": "session"}])
    monkeypatch.setattr(mop, "_gate_probe_due", lambda *a, **k: True)
    monkeypatch.setattr(mop, "review_probe_minutes", lambda db=None: 1)
    _sweep(mop, mop.quota_probe_sweep, mop.db)    # no gate check stands in front of the probe
    assert len(mop.children.started) == 1 and len(mop.children.fds()) == 1
    assert pools.rs.free("claude") == 2
    # A claude retry in the same sweep is still held by that gate: its child probes
    # first, and retries only when the probe says the limit has reset.
    attempts = []
    monkeypatch.setattr(mop, "_attempt_retry", lambda payload, db=None: attempts.append(1))
    monkeypatch.setattr(mop.fquota, "model_scope", lambda model: "session")
    monkeypatch.setattr(mop.fquota, "gate", lambda scope, db=None: {"state": "closed"})
    monkeypatch.setattr(mop, "run_probe", lambda model, db=None, **k: "limit")
    assert _sweep(mop, mop._try_start_locked, _payload("operator/cl"), mop.db) is True
    mop._cmd_review_lock_run([",".join(map(str, mop.children.fds())), _payload("operator/cl"),
                              mop.db])
    assert attempts == []


def test_a_vendor_gate_is_still_not_probed(pools, mop, monkeypatch):
    monkeypatch.setattr(mop.fquota, "closed_gates", lambda db=None: [{"scope": "vendor:codex"}])
    monkeypatch.setattr(mop, "_gate_probe_due", lambda *a, **k: True)
    monkeypatch.setattr(mop, "review_probe_minutes", lambda db=None: 1)
    assert mop._gate_probe_model({"scope": "vendor:codex"}) is None
    _sweep(mop, mop.quota_probe_sweep, mop.db)
    assert mop.children.started == []
    slots = mop.lib.fleet_dir() / "locks" / "review-slots"
    assert not slots.exists() or not list(slots.glob("codex.*"))    # no slot file touched


# ---------------------------------------------------- the drain stays outside

@pytest.fixture
def drain_wire(mp, monkeypatch, tmp_path):                                      # noqa: F811
    """test_mopsus_review_retry's autouse `_wire`, for this one test."""
    monkeypatch.setenv("EUNOMIA_FLEET_DIR", str(tmp_path / ".fleet"))
    monkeypatch.delenv("FLEET_NTFY_URL", raising=False)
    monkeypatch.delenv("FLEET_ANGELIA_URL", raising=False)
    monkeypatch.setattr(mp.fwatch, "_token", lambda: ("test-token", ""))
    monkeypatch.setattr(mp.fwatch, "repos", lambda: ["operator/sniff"])


def test_the_drain_takes_no_slot_and_still_runs_its_retries(drain_wire, w):    # noqa: F811
    rs = w.mp.reviewslots
    held = []
    for pool in rs.POOLS:
        while True:
            got = rs.acquire({pool})
            if not got:
                break
            held.append(got)
    try:
        assert all(rs.free(p) == 0 for p in rs.POOLS)
        for pr in range(1, 6):
            w.seed(pr, started=f"2026-09-27T00:00:0{pr}Z")
        w.delay = 0.05
        w.reopen()
        w.sweep()
        assert sorted(pr for _r, pr in w.calls) == [1, 2, 3, 4, 5]
        assert w.peak == 2                        # review_drain_concurrency, not the pools
        assert all(rs.free(p) == 0 for p in rs.POOLS)   # and it freed nothing, took nothing
        assert not w.mp._slot_state["started"]
    finally:
        for got in held:
            got.release()


def test_the_drain_and_the_families_refresh_start_through_their_own_lock(pools, mop):
    assert _sweep(mop, mop._try_start_locked, "7", mop.db, lock=mop._DRAIN_LOCK,
                  command="_review-drain-run") is True
    assert _sweep(mop, mop._try_start_locked, "", mop.db, lock=mop._FAMILIES_REFRESH_LOCK,
                  command="_families-refresh-run") is True
    assert [len(f) for _a, f in mop.children.started] == [1, 1]
    assert mop._slot_state["started"] is False
    assert not (mop.lib.fleet_dir() / "locks" / "review-retry.lock").exists()
    # the same lock again: busy, as before
    assert mop._try_start_locked("7", mop.db, lock=mop._DRAIN_LOCK,
                                 command="_review-drain-run") is False
    assert pools.rs.free("claude") == 3


# ------------------------------------------------- a two-pool spend of its own

def test_a_two_pool_retry_is_not_starved(pools, mop):
    pools.size(claude=1, codex=1)
    pools.gate.clear()
    pools.job("operator/cl", 1)                    # a queue spend running in the claude pool
    pools.run_pass()
    pools.until("the dispatch", lambda: pools.running == [1])
    assert _sweep(mop, mop._try_start_locked, _payload(BOTH), mop.db) is False
    assert json.loads(mop.reviewslots.slot_wanted_path().read_text())["pools"] \
        == ["claude", "codex"]
    pools.job("operator/cx", 2)                    # codex is free, but the retry needs it
    pools.job("operator/cl", 3)
    pools.run_pass()
    assert pools.dispatched == [1]                # the queue starts no job in either pool
    assert pools.waits_on(2)[0] == {"codex"} and pools.waits_on(3)[0] == {"claude"}
    pools.idle()                                  # the running spend ends
    assert _sweep(mop, mop._try_start_locked, _payload(BOTH), mop.db) is True
    assert len(mop.children.fds()) == 3


def _resume_world(pools, mop, monkeypatch):
    """What `_resume_interrupted` and `_resume_review_path` read, stood in."""
    monkeypatch.setattr(mop.fquota, "gate", lambda scope, db=None: {"state": "open"})
    monkeypatch.setattr(mop, "_pull_state",
                        lambda repo, pr: (200, {"state": "open", "head": {"sha": "deadbeef"}}))
    monkeypatch.setattr(mop.fwatch, "dispatch_leases",
                        lambda: {(BOTH, "0009-x"): {"id": "L1"}})
    monkeypatch.setattr(mop.fwatch.lib, "is_orphaned", lambda rec: True)
    monkeypatch.setattr(mop.fquota, "review_path_held", lambda repo, db=None: False)
    monkeypatch.setattr(mop, "_unconsumed_request", lambda lease, db=None: False)
    monkeypatch.setattr(mop, "_interrupted_resume_counts", lambda *a, **k: (0, 0))
    monkeypatch.setattr(mop, "review_retry_limit", lambda db=None: 2)
    monkeypatch.setattr(mop, "_review_requeue_count", lambda *a, **k: 0)
    monkeypatch.setattr(mop, "_emit_review_requeued", lambda *a, **k: (True, None))
    written = []
    monkeypatch.setattr(mop, "_write_resume_request", lambda *a, **k: written.append(a))
    return written


def _interrupted(mop):
    row = {"repo": BOTH, "plan_id": "0009-x", "lease": "L1", "pr": 7}
    outcome, _kw = mop._resume_interrupted(row, "fix-session-killed", mop.db)
    return outcome == mop.RESUMED


def _review_path(mop):
    row = {"repo": BOTH, "plan_id": "0009-x"}
    entry = {"held": "session", "pr": 7, "head": "deadbeef"}
    return mop._resume_review_path(row, entry, mop.db)[0] == "resumed"


@pytest.mark.parametrize("resume", [_interrupted, _review_path], ids=["interrupted", "review path"])
def test_a_two_pool_resume_is_not_starved_as_the_pools_alternate(pools, mop, monkeypatch, resume):
    written = _resume_world(pools, mop, monkeypatch)
    pools.size(claude=1, codex=1)
    claude = pools.hold("claude")
    pools.held.clear()
    codex = None
    assert _sweep(mop, resume, mop) is False      # misses on claude
    assert json.loads(mop.reviewslots.slot_wanted_path().read_text())["pools"] \
        == ["claude", "codex"]                    # both pools, not only the full one
    nxt = 10

    def queue_jobs_arrive():
        nonlocal nxt
        pools.job("operator/cx", nxt)
        pools.job("operator/cl", nxt + 1)
        nxt += 2
        pools.run_pass()

    for round_ in range(2):
        # claude frees while codex is full ...
        claude.release()
        codex = pools.hold("codex")
        pools.held.clear()
        queue_jobs_arrive()
        assert pools.dispatched == [], "a queue job started while the marker was fresh"
        assert _sweep(mop, resume, mop) is False
        # ... then codex frees while claude is full
        codex.release()
        claude = pools.hold("claude")
        pools.held.clear()
        queue_jobs_arrive()
        assert pools.dispatched == []
        assert _sweep(mop, resume, mop) is False
    claude.release()                              # both pools are empty now
    assert _sweep(mop, resume, mop) is True       # the very next sweep's resume gets in
    assert len(written) == 1
    assert not mop.reviewslots.slot_wanted_path().exists()
    assert pools.rs.free("claude") == 1 and pools.rs.free("codex") == 1   # held only while writing


# ---------------------------------------------------------- the marker steers

def test_a_marker_naming_codex_holds_a_codex_job_and_lets_a_claude_job_through(pools, mop):
    mop.reviewslots.write_slot_wanted(["a review retry"], {"codex"})
    pools.job("operator/cx", 1)
    pools.job("operator/cl", 2)
    pools.run_pass()
    pools.until("the claude job", lambda: pools.row(2)[0] == "done")
    assert pools.waits_on(1)[0] == {"codex"}
    assert pools.dispatched == [2]


def test_two_rows_of_one_head_start_one_child(pools, mop):
    # An auto-hold row at ordinal 1 and a quota row at ordinal 2 of one head: the
    # retry resets and re-dispatches the whole round, so only one child may run.
    assert _sweep(mop, mop._try_start_locked, _payload("operator/cl", ordinal=1), mop.db) is True
    assert _sweep(mop, mop._try_start_locked, _payload("operator/cl", ordinal=2), mop.db) is False
    assert len(mop.children.started) == 1
    assert not mop.reviewslots.slot_wanted_path().exists()    # not a pool wait

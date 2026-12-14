"""Plan 0282: `fleet-depsd serve` ends its own loop (exit 75) once its pin has
moved to a clean, reviewed commit and nothing it started is still running.

`cmd_serve` is driven for real against a temporary git worktree standing in
for the pin; time is a fake clock that the loop's own `time.sleep` advances."""
import importlib.machinery
import importlib.util
import os
import plistlib
import signal
import subprocess
import threading
import time as real_time
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
BIN = ROOT / "bin"
POLL = 60
# How long a test's gate holds a review or deps pass busy. It must outlast
# `run_for`'s 20 s real-time deadline: a gate that gives up first lets the
# pass clear on its own and the loop exit 75 before the test has looked
# (eunomia#1893, one red CI run under 8-worker load). Every gate is released
# by the test, or by the fixture's teardown, long before this.
GATE_HOLD = 60


def _load():
    loader = importlib.machinery.SourceFileLoader("fleet_depsd_selfrestart",
                                                  str(BIN / "fleet-depsd"))
    spec = importlib.util.spec_from_loader("fleet_depsd_selfrestart", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def _git(path, *a):
    return subprocess.run(["git", "-C", str(path), *a], check=True,
                          capture_output=True, text=True).stdout.strip()


class Clock:
    def __init__(self):
        self.t = 1000.0
        self.lock = threading.Lock()
        self.main = threading.current_thread()

    def time(self):
        return self.t

    def sleep(self, s):
        if threading.current_thread() is self.main:
            self.t += s
        real_time.sleep(0.0005)


class Harness:
    def __init__(self, tmp_path, monkeypatch):
        monkeypatch.setenv("EUNOMIA_FLEET_DIR", str(tmp_path / "fleet-dir"))
        monkeypatch.setenv("FLEET_DB", str(tmp_path / "fleet.db"))
        self.d = _load()
        self.tmp = tmp_path
        self.wt = tmp_path / "pin"
        self.wt.mkdir()
        _git(self.wt, "init", "-q")
        _git(self.wt, "-c", "user.name=t", "-c", "user.email=t@t", "commit",
             "-q", "--allow-empty", "-m", "one")
        self.loaded = _git(self.wt, "rev-parse", "HEAD")
        self.clock = Clock()
        d = self.d
        self.released = []
        self.closed = []
        self.checks = []                     # clock value of each _restart_check
        self.decision = "restart"
        self.running = False
        self.review_gate = None
        self.gates = []                      # released at teardown
        self.warnings = []
        monkeypatch.setattr(d, "time", SimpleNamespace(
            time=self.clock.time, sleep=self.clock.sleep))
        monkeypatch.setattr(d, "_depsd_bind", lambda: ("127.0.0.1", 0))
        monkeypatch.setattr(d, "_depsd_poll", lambda: POLL)
        monkeypatch.setattr(d, "_single_instance", lambda: 99)
        monkeypatch.setattr(d, "acquire_service_lease", lambda h, s: "lease-1")
        monkeypatch.setattr(d, "_release_lease",
                            lambda lid, env: self.released.append(lid) or True)
        real_close = os.close

        def close(fd):                 # os is process-global: only fake ours
            if fd == 99:
                self.closed.append(fd)
            else:
                real_close(fd)
        monkeypatch.setattr(d.os, "close", close)
        monkeypatch.setattr(d.lib, "touch_heartbeat", lambda sid: None)
        monkeypatch.setattr(d, "_fetch_secret", lambda: "s")
        monkeypatch.setattr(d, "_fetch_attest_token", lambda: "t")
        monkeypatch.setattr(d, "recompute", lambda *a, **k: None)
        monkeypatch.setattr(d, "_reconcile_plan_reviews", lambda *a, **k: None)
        monkeypatch.setattr(d, "_run_plan_review_worker", self._review)
        monkeypatch.setattr(d, "_pin_advanced_fingerprint", lambda: None)
        monkeypatch.setattr(d.watch, "_watcher_worktree",
                            lambda: (str(self.wt), self.loaded))
        monkeypatch.setattr(d.watch, "_restart_check", self._restart_check)
        monkeypatch.setattr(d.watch, "_launched_still_running",
                            lambda: self.running)
        monkeypatch.setattr(d, "warn", self.warnings.append)
        self.handlers = {}
        self.ctxs = []
        monkeypatch.setattr(d, "signal", SimpleNamespace(
            SIGTERM=signal.SIGTERM, SIGINT=signal.SIGINT,
            signal=lambda sig, fn: self.handlers.__setitem__(sig, fn)))
        base = d._Ctx

        def mk(*a, **k):
            c = base(*a, **k)
            self.ctxs.append(c)
            return c
        monkeypatch.setattr(d, "_Ctx", mk)
        self.args = SimpleNamespace(once=False, db=str(tmp_path / "fleet.db"))

    def _review(self, *a, **k):
        if self.review_gate is not None:
            self.review_gate.wait(GATE_HOLD)

    def _restart_check(self, worktree, head, dry_run=False):
        self.checks.append(self.clock.t)
        return self.decision, f"HEAD moved to {head[:7]} (current)"

    def move_head(self):
        _git(self.wt, "-c", "user.name=t", "-c", "user.email=t@t", "commit",
             "-q", "--allow-empty", "-m", "two")


@pytest.fixture
def h(tmp_path, monkeypatch):
    harness = Harness(tmp_path, monkeypatch)
    yield harness
    for gate in harness.gates + [harness.review_gate]:
        if gate is not None:
            gate.set()


def run_for(h, seconds, act=None):
    """Run the loop until `seconds` of fake time pass or it exits."""
    out = {}
    t = threading.Thread(target=lambda: out.setdefault(
        "rc", h.d.cmd_serve(h.args)), daemon=True)
    h.clock.main = t
    start = h.clock.t
    t.start()
    deadline = real_time.time() + 20
    while t.is_alive() and h.clock.t - start < seconds and real_time.time() < deadline:
        if act:
            act(h.clock.t - start)
        t.join(0.002)
    return out, t


def test_restart_when_head_moved_and_idle(h):
    h.move_head()
    out, t = run_for(h, 10 * POLL)
    t.join(5)
    assert out.get("rc") == 75
    assert h.released == ["lease-1"]
    assert 99 in h.closed
    assert len(h.checks) == 1


def test_unmoved_head_never_checks_or_exits(h, monkeypatch):
    out, t = run_for(h, 5 * POLL)
    assert t.is_alive()
    assert h.checks == []
    assert "rc" not in out
    _end(h, t)


def _end(h, t):
    """End a loop still running, through the handler `cmd_serve` installed."""
    h.handlers[signal.SIGTERM](signal.SIGTERM, None)
    t.join(5)


def test_declined_keeps_serving_and_backs_off(h):
    h.decision = "declined"
    h.move_head()
    out, t = run_for(h, 8 * POLL)
    assert t.is_alive() and "rc" not in out
    assert len(h.checks) >= 2
    assert h.checks[1] - h.checks[0] == pytest.approx(2 * POLL, abs=2)
    _end(h, t)


def test_a_running_child_blocks_until_it_ends(h):
    h.running = True
    h.move_head()
    out, t = run_for(h, 4 * POLL)
    assert t.is_alive() and "rc" not in out
    h.running = False
    t.join(5)
    assert out.get("rc") == 75


def test_a_busy_review_pass_blocks_until_it_clears(h):
    h.review_gate = threading.Event()
    h.move_head()
    out, t = run_for(h, 4 * POLL)
    assert t.is_alive() and "rc" not in out
    # plan 0320: the check runs even while a review is in flight, and an admitted
    # restart tells the review pass to start nothing new
    assert len(h.checks) == 1
    assert h.ctxs[0].restart_pending
    h.review_gate.set()
    t.join(5)
    assert out.get("rc") == 75
    assert len(h.checks) == 2           # re-checked immediately before it ran


def test_a_declined_restart_never_stops_the_review_pass(h):
    h.review_gate = threading.Event()
    h.decision = "declined"
    h.move_head()
    out, t = run_for(h, 4 * POLL)
    assert t.is_alive() and "rc" not in out
    assert h.checks and not h.ctxs[0].restart_pending
    _end(h, t)


def test_a_busy_deps_pair_blocks_until_it_clears(h):
    gate = threading.Event()
    h.gates.append(gate)
    h.d._run_deps_pair = lambda *a: gate.wait(GATE_HOLD)
    h.move_head()
    out, t = run_for(h, 4 * POLL, act=lambda e: h.ctxs and h.ctxs[0].want_deps("r", 1))
    assert t.is_alive() and "rc" not in out
    assert h.ctxs[0].deps_busy.is_set()
    gate.set()
    t.join(5)
    assert out.get("rc") == 75


def test_deps_flag_is_set_around_a_pair(monkeypatch):
    d = _load()
    seen = {}
    ctx = SimpleNamespace(
        deps_event=threading.Event(), deps_busy=threading.Event(),
        take_deps=None)
    pairs = [("r", 1)]

    def take():
        seen["busy_at_take"] = ctx.deps_busy.is_set()
        if pairs:
            return pairs.pop()
        ctx.deps_event.clear()
        return None

    ctx.take_deps = take
    stop = {"now": False}

    def run(repo, n):
        seen["busy_in_run"] = ctx.deps_busy.is_set()
        stop["now"] = True

    monkeypatch.setattr(d, "_run_deps_pair", run)
    ctx.deps_event.set()
    d._deps_loop(ctx, stop)
    assert seen == {"busy_at_take": True, "busy_in_run": True}
    assert not ctx.deps_busy.is_set()


def test_hand_moved_pin_is_noticed_within_one_poll(h):
    out = {}
    moved = {"done": False}

    def act(elapsed):
        if elapsed >= 5 and not moved["done"]:
            moved["done"] = True
            h.move_head()

    out, t = run_for(h, 3 * POLL, act)
    t.join(5)
    assert out.get("rc") == 75
    assert h.checks and h.checks[0] - 1000.0 <= 5 + POLL + 3


def test_unresolvable_worktree_warns_once_and_keeps_running(h, monkeypatch):
    monkeypatch.setattr(h.d.watch, "_watcher_worktree", lambda: (None, None))
    out, t = run_for(h, 4 * POLL)
    assert t.is_alive() and "rc" not in out
    assert h.checks == []
    assert sum("self-restart" in w for w in h.warnings) == 1
    _end(h, t)


def test_sigterm_still_exits_zero(h):
    out, t = run_for(h, 2 * POLL)
    _end(h, t)
    assert out.get("rc") == 0
    assert h.released == ["lease-1"]


def test_plist_keepalive_pairs_with_a_non_zero_restart_code():
    plist = plistlib.loads(
        (ROOT / "launchd" / "org.eunomia.fleet-depsd.plist").read_bytes())
    assert plist["KeepAlive"] == {"SuccessfulExit": False}
    assert _load().RESTART_EXIT != 0

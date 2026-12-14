"""Plan 0320 D1/D6: `bin/reviewslots.py`, the review pools.

Real slot files under a temp fleet dir, real `flock`s, real child processes for
the cases that need a holder that dies. The orchestrator and `fleet-models` are
stood in only for `pools_for_seats`, which they feed.
"""
import importlib.machinery
import importlib.util
import json
import os
import re
import subprocess
import sys
import textwrap
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

BIN = Path(__file__).resolve().parent.parent / "bin"
TIMEOUT = 30


def _load(name, path):
    ldr = importlib.machinery.SourceFileLoader(name, str(path))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, ldr))
    ldr.exec_module(mod)
    return mod


@pytest.fixture
def rs(tmp_path, monkeypatch):
    monkeypatch.setenv("EUNOMIA_FLEET_DIR", str(tmp_path / "fleet"))
    monkeypatch.setenv("FLEET_DB", str(tmp_path / "fleet.db"))
    return _load("reviewslots_under_test", BIN / "reviewslots.py")


def _sizes(rs, monkeypatch, **n):
    sizes = {p: rs.REVIEW_SLOTS_DEFAULT for p in rs.POOLS}
    sizes.update(n)
    monkeypatch.setattr(rs, "sizes", lambda db=None: dict(sizes))
    return sizes


def _child(tmp_path, body):
    """Start `body` in a python child that has `rs` loaded; wait for its first line."""
    script = tmp_path / "child_script.py"
    script.write_text(textwrap.dedent("""
        import importlib.machinery, importlib.util, sys, time
        ldr = importlib.machinery.SourceFileLoader("rs", sys.argv[1])
        rs = importlib.util.module_from_spec(importlib.util.spec_from_loader("rs", ldr))
        ldr.exec_module(rs)
        rs.sizes = lambda db=None: {p: int(sys.argv[2]) for p in rs.POOLS}
    """) + textwrap.dedent(body))
    return script


def _spawn(script, size, *extra):
    return subprocess.Popen(
        [sys.executable, "-I", str(script), str(BIN / "reviewslots.py"), str(size), *extra],
        stdout=subprocess.PIPE, text=True, env=dict(os.environ))


# ------------------------------------------------------------------ acquire

def test_pools_equal_fleet_quotas_constants():
    quota = _load("fleet_quota_for_pools", BIN / "fleet-quota")
    rs = _load("reviewslots_pools", BIN / "reviewslots.py")
    assert rs.POOLS == (quota.CLAUDE_ACCOUNT,) + quota.VENDOR_ACCOUNTS


def test_acquire_takes_up_to_the_pool_size_then_misses(rs, monkeypatch):
    _sizes(rs, monkeypatch, codex=2)
    a, b = rs.acquire({"codex"}), rs.acquire({"codex"})
    assert a.slots == {"codex": 0} and b.slots == {"codex": 1}
    miss = rs.acquire({"codex"})
    assert not miss and miss.full == ["codex"]
    assert rs.free("codex") == 0 and rs.free("claude") == 3


def test_releasing_frees_a_slot(rs, monkeypatch):
    _sizes(rs, monkeypatch, codex=1)
    held = rs.acquire({"codex"})
    assert not rs.acquire({"codex"})
    held.release()
    held.release()                                # twice is harmless
    with rs.acquire({"codex"}) as again:
        assert again.slots == {"codex": 0}
    assert rs.free("codex") == 1                  # the context manager released it


def test_an_empty_set_holds_nothing_and_is_never_full(rs, monkeypatch):
    _sizes(rs, monkeypatch, **{p: 1 for p in ("claude", "codex", "gemini", "muse")})
    held = rs.acquire(set())
    assert held and held.fds == [] and held.slots == {}


def test_a_child_that_dies_frees_its_slots(rs, monkeypatch, tmp_path):
    script = _child(tmp_path, """
        held = rs.acquire({"claude", "codex"})
        print("held", flush=True)
        time.sleep(120)
    """)
    proc = _spawn(script, 1)
    try:
        assert proc.stdout.readline().strip() == "held"
        _sizes(rs, monkeypatch, **{p: 1 for p in rs.POOLS})
        miss = rs.acquire({"claude", "codex"})
        assert not miss and sorted(miss.full) == ["claude", "codex"]
    finally:
        proc.kill()
        proc.wait(TIMEOUT)
    with rs.acquire({"claude", "codex"}) as held:
        assert set(held.slots) == {"claude", "codex"}


def test_a_two_pool_acquire_is_all_or_nothing(rs, monkeypatch):
    _sizes(rs, monkeypatch, codex=1)
    full = rs.acquire({"codex"})
    miss = rs.acquire({"claude", "codex"})
    assert not miss and miss.full == ["codex"]
    assert rs.free("claude") == 3                 # nothing was kept from `claude`
    full.release()
    both = rs.acquire({"claude", "codex"})
    assert both.slots == {"claude": 0, "codex": 0}


def test_a_miss_names_every_full_pool(rs, monkeypatch):
    _sizes(rs, monkeypatch, claude=1, gemini=1)
    held = [rs.acquire({"claude"}), rs.acquire({"gemini"})]
    miss = rs.acquire({"claude", "codex", "gemini"})
    assert not miss and miss.full == ["claude", "gemini"]
    assert rs.free("codex") == 3
    for h in held:
        h.release()


def test_two_processes_wanting_the_same_two_pools_never_both_win(rs, tmp_path):
    script = _child(tmp_path, """
        start = float(sys.argv[3])
        while time.time() < start:
            pass
        got = rs.acquire({"claude", "codex"})
        print("won" if got else "missed " + ",".join(got.full), flush=True)
        if got:
            time.sleep(2)
    """)
    start = time.time() + 1.0
    procs = [_spawn(script, 1, str(start)) for _ in range(2)]
    try:
        lines = [p.stdout.readline().strip() for p in procs]
    finally:
        for p in procs:
            p.kill()
            p.wait(TIMEOUT)
    assert lines.count("won") <= 1
    assert all(l == "won" or l.startswith("missed") for l in lines)


def test_two_processes_wanting_different_pools_both_win(rs, tmp_path):
    """The old single slot let one of them in; the pools let both."""
    script = _child(tmp_path, """
        got = rs.acquire({sys.argv[3]})
        print("won" if got else "missed", flush=True)
        time.sleep(3)
    """)
    procs = [_spawn(script, 1, pool) for pool in ("claude", "codex")]
    try:
        lines = [p.stdout.readline().strip() for p in procs]
    finally:
        for p in procs:
            p.kill()
            p.wait(TIMEOUT)
    assert lines == ["won", "won"]


def test_a_holder_blocks_a_second_taker_that_neither_waits_nor_holds(rs, monkeypatch, tmp_path):
    script = _child(tmp_path, """
        held = rs.acquire({"claude", "codex"})
        print("held", flush=True)
        time.sleep(120)
    """)
    proc = _spawn(script, 1)
    try:
        assert proc.stdout.readline().strip() == "held"
        _sizes(rs, monkeypatch, **{p: 1 for p in rs.POOLS})
        started = time.time()
        miss = rs.acquire({"claude", "codex"})
        assert time.time() - started < 5          # a miss returns at once
        assert not miss and rs.free("gemini") == 1
    finally:
        proc.kill()
        proc.wait(TIMEOUT)


def test_lowering_the_size_counts_holders_above_it(rs, monkeypatch):
    _sizes(rs, monkeypatch, codex=3)
    held = [rs.acquire({"codex"}) for _ in range(3)]
    assert [h.slots["codex"] for h in held] == [0, 1, 2]
    _sizes(rs, monkeypatch, codex=1)
    held[2].release()
    held[0].release()
    # one holder is still running (index 1, above the new size), so the pool of 1 is full
    assert not rs.acquire({"codex"})
    assert held[1].fds
    held[1].release()
    assert rs.acquire({"codex"}).slots == {"codex": 0}


def test_lowering_the_size_to_two_with_three_running_admits_nothing_until_one_ends(rs, monkeypatch):
    _sizes(rs, monkeypatch, codex=3)
    held = [rs.acquire({"codex"}) for _ in range(3)]
    _sizes(rs, monkeypatch, codex=2)
    held[0].release()
    assert not rs.acquire({"codex"})                # 2 running (1 and 2), size 2
    held[1].release()
    assert rs.acquire({"codex"})                    # 1 running, size 2


def test_free_counts_by_recorded_holders_and_never_locks_a_slot(rs, monkeypatch):
    _sizes(rs, monkeypatch, codex=3)
    assert rs.free("codex") == 3
    a = rs.acquire({"codex"})
    assert rs.free("codex") == 2
    # a probe must not make a concurrent acquire miss: take every slot's lock path
    # through free() while another fd tries the lock
    import fcntl
    fd = os.open(rs._slot_path("codex", 1), os.O_RDWR | os.O_CREAT)
    rs.free("codex")
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)   # would raise if free() held it
    os.close(fd)
    a.release()
    assert rs.free("codex") == 3


def test_a_raise_while_opening_a_later_slot_releases_the_earlier_ones(rs, monkeypatch):
    _sizes(rs, monkeypatch, claude=3, codex=3)
    real = rs._try_lock

    def boom(pool, i, create=True):
        if pool == "codex":
            raise OSError("too many open files")
        return real(pool, i, create)

    monkeypatch.setattr(rs, "_try_lock", boom)
    with pytest.raises(OSError):
        rs.acquire({"claude", "codex"})
    monkeypatch.setattr(rs, "_try_lock", real)
    assert rs.free("claude") == 3
    held = [rs.acquire({"claude"}) for _ in range(3)]
    assert all(held)                                # the leaked fd would have kept one locked


def test_a_fairness_wait_is_recorded_in_its_reason(rs):
    r = rs.slot_wait_reason({"claude"}, {"claude", "gemini"}, fairness=True)
    assert rs.parse_slot_wait(r) == ({"claude"}, {"claude", "gemini"})
    assert rs.is_fairness_wait(r)
    assert not rs.is_fairness_wait(rs.slot_wait_reason({"claude"}, {"claude", "gemini"}))


# -------------------------------------------------------------------- sizes

def test_sizes_reads_the_setting_and_defaults_a_pool_the_row_lacks(rs, tmp_path):
    fc = _load("fleet_config_for_sizes", BIN / "fleet-config")
    db = tmp_path / "fleet.db"
    assert rs.sizes(db) == {"claude": 3, "codex": 3, "gemini": 3, "muse": 3}
    con = fc.connect(str(db))
    fc.set_value(con, "review_slots", "codex=5")
    con.execute("UPDATE fleet_setting SET value='claude=2' WHERE key='review_slots'")
    con.commit()
    con.close()
    assert rs.sizes(db) == {"claude": 2, "codex": 3, "gemini": 3, "muse": 3}


# --------------------------------------------------------------- the seats

class _Models:
    """What `pools_for_seats` reads off `fleet-models`."""

    def __init__(self, seats, chosen=None, members=None, boom=()):
        self.seats, self.chosen, self.members, self.boom = seats, chosen or {}, members or {}, boom

    def resolve(self, con, repo, position, ordinal):
        if ordinal in self.boom:
            raise RuntimeError("unreadable")
        return self.seats.get(ordinal), "repo"

    def parse_auto_value(self, value):
        m = re.fullmatch(r"auto-(\w+)", value or "")
        return (m.group(1), None) if m else None

    def resolve_auto(self, con, repo, position, ordinal, tier, preferred=None, launch=False):
        assert launch is False
        return {"runner": self.chosen.get(tier)}

    def auto_members(self, tier, position, repo, ordinal):
        return [(n, True, None) for n in self.members.get(tier, [])]


def _orch():
    real = _load("orchestrator_for_pools", BIN / "orchestrator")
    runners = dict(real.RUNNERS)
    runners["gemini-argon-x"] = SimpleNamespace(needs="local_cli", family="google",
                                                model="gemini-argon-x")
    return SimpleNamespace(RUNNERS=runners, SEAT_UNKNOWN=real.SEAT_UNKNOWN,
                           runner_account=real.runner_account)


@pytest.fixture(scope="module")
def orch():
    os.environ.setdefault("EUNOMIA_FLEET_DIR", "/nonexistent-for-pools-test")
    return _orch()


@pytest.mark.parametrize("runner,pool", [
    ("sub-opus", "claude"), ("sub-codex", "codex"),
    ("sub-antigravity", "gemini"), ("sub-muse", "muse"),
    ("gemini-argon-x", "gemini"),                 # a model's own limit belongs to its vendor's pool
])
def test_a_seat_maps_to_its_vendors_pool(rs, orch, runner, pool):
    seats = _Models({1: runner})
    assert rs.pools_for_seats(None, "operator/x", "code_reviewer", [1], orch, seats) == {pool}


def test_every_active_ordinal_adds_its_pool(rs, orch):
    seats = _Models({1: "sub-opus", 2: "sub-codex"})
    assert rs.pools_for_seats(None, "operator/x", "code_reviewer", [1, 2], orch, seats) \
        == {"claude", "codex"}


def test_a_list_seat_takes_the_pool_of_every_member(rs, orch):
    seats = _Models({1: "auto-top"}, chosen={"top": "sub-opus"},
                    members={"top": ["sub-opus", "sub-codex"]})
    assert rs.pools_for_seats(None, "operator/x", "code_reviewer", [1], orch, seats) \
        == {"claude", "codex"}


def test_a_list_seat_whose_members_cannot_be_listed_takes_every_pool(rs, orch):
    class NoMembers(_Models):
        def auto_members(self, *a, **k):
            raise RuntimeError("policy unreadable")
    seats = NoMembers({1: "auto-top"}, chosen={"top": "sub-opus"})
    assert rs.pools_for_seats(None, "operator/x", "code_reviewer", [1], orch, seats) \
        == set(rs.POOLS)


def test_a_held_auto_slot_takes_nothing(rs, orch):
    seats = _Models({1: "auto-top"}, chosen={}, members={"top": ["sub-opus"]})
    assert rs.pools_for_seats(None, "operator/x", "code_reviewer", [1], orch, seats) == set()


@pytest.mark.parametrize("runner", ["api-sonnet", "local-qwen", "hosted-glm-5.3"])
def test_an_api_key_or_local_seat_takes_nothing(rs, orch, runner):
    seats = _Models({1: runner})
    assert rs.pools_for_seats(None, "operator/x", "code_reviewer", [1], orch, seats) == set()


@pytest.mark.parametrize("seats", [
    _Models({1: "no-such-runner"}),                # an unknown runner
    _Models({1: "sub-opus"}, boom=(1,)),           # a read that raises
    _Models({}),                                   # an active ordinal with no row
])
def test_an_unplaceable_seat_takes_every_pool(rs, orch, seats):
    assert rs.pools_for_seats(None, "operator/x", "code_reviewer", [1], orch, seats) \
        == set(rs.POOLS)


def test_a_runner_with_an_unknown_account_takes_every_pool(rs, orch):
    odd = SimpleNamespace(RUNNERS={"odd": object()}, SEAT_UNKNOWN="?",
                          runner_account=lambda runner, repo, position: "?")
    assert rs.pools_for_seats(None, "r", "code_reviewer", [1], odd, _Models({1: "odd"})) \
        == set(rs.POOLS)


@pytest.mark.parametrize("scope,pools", [
    ("session", {"claude"}), ("weekly", {"claude"}), ("model:opus", {"claude"}),
    ("vendor:codex", None), ("credential", None), ("anything-else", None),
])
def test_pool_for_scope(rs, scope, pools):
    assert rs.pool_for_scope(scope) == (set(rs.POOLS) if pools is None else pools)


# ------------------------------------------------------------------ marker

def _marker(rs, body, age=0):
    path = rs.slot_wanted_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body)
    if age:
        old = time.time() - age
        os.utime(path, (old, old))


def test_no_marker_names_no_pool(rs):
    assert rs.wanted_pools() == set() and not rs.review_slot_wanted()


def test_a_marker_in_the_new_format_names_its_pools(rs):
    rs.write_slot_wanted(["a gate probe"], {"codex", "claude"})
    assert json.loads(rs.slot_wanted_path().read_text())["pools"] == ["claude", "codex"]
    assert rs.slot_wanted("codex") and rs.slot_wanted("claude") and not rs.slot_wanted("muse")
    rs.clear_slot_wanted()
    assert not rs.review_slot_wanted()


@pytest.mark.parametrize("body", ["{}", json.dumps({"at": "x", "waiting": ["a review retry"]}),
                                  "not json at all"])
def test_a_marker_without_pools_names_every_pool(rs, body):
    _marker(rs, body)
    assert rs.wanted_pools() == set(rs.POOLS)


def test_the_marker_is_stale_after_660_seconds(rs):
    for age, want in ((659, True), (661, False)):
        _marker(rs, json.dumps({"pools": ["codex"]}), age=age)
        assert rs.review_slot_wanted() is want
    assert rs.SLOT_WANTED_FRESH_SECONDS == 660


# --------------------------------------------------------------- the reason

def test_parse_slot_wait_reads_what_slot_wait_reason_writes(rs):
    reason = rs.slot_wait_reason({"claude"}, {"codex", "claude"})
    assert reason == "waiting for a review slot: claude; needs claude,codex"
    assert reason.startswith(rs.SLOT_WAIT_PREFIX)
    assert rs.parse_slot_wait(reason) == ({"claude"}, {"claude", "codex"})
    assert rs.parse_slot_wait(rs.slot_wait_reason({"muse", "gemini"}, {"gemini", "muse"})) \
        == ({"gemini", "muse"}, {"gemini", "muse"})


@pytest.mark.parametrize("reason", [None, "", "CI is still running on abcd1234",
                                    "mopsus is waiting for the review slot",
                                    "waiting for a review slot: claude"])
def test_parse_slot_wait_is_none_for_any_other_reason(rs, reason):
    assert rs.parse_slot_wait(reason) is None


def test_a_dead_holders_recycled_pid_does_not_count_as_a_busy_slot(rs, monkeypatch):
    _sizes(rs, monkeypatch, codex=2)
    path = rs._slot_path("codex", 0)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(str(os.getpid()))        # a live pid, but nothing holds the lock
    assert rs.free("codex") == 2
    assert path.read_text() == ""            # the stale record is cleared
    assert rs.acquire({"codex"})

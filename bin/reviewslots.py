#!/usr/bin/env python3
"""reviewslots.py — a review takes a slot in each vendor account's pool
(plan 0320, ADR-0038).

One pool per meter account (`POOLS`). A pool holds `review_slots` slots, each
a file under `locks/review-slots/` held by a non-blocking `flock`, so a holder
that dies frees its slot with it. `acquire(pools)` takes one slot in every pool
it is given, or none: it never blocks, never sleeps, and never holds one pool's
slot while it looks at another's.

The queue (`bin/fleet-plan-review`, run by `bin/fleet-depsd`) and mopsus
(`bin/mopsus`) are the two takers. mopsus's "I am waiting" marker lives here
too, now per pool, so both read one definition of it.

Loaded by path (SourceFileLoader) like the other bin/ helpers; not run directly.
It loads neither `orchestrator` nor `fleet-models`: callers hand in the modules
they already hold.
"""
import fcntl
import importlib.machinery
import importlib.util
import json
import os
import re
import time
from pathlib import Path

BIN = Path(__file__).resolve().parent


def _load(name, path):
    ldr = importlib.machinery.SourceFileLoader(name, str(path))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, ldr))
    ldr.exec_module(mod)
    return mod


lib = _load("fleetlib", BIN / "fleetlib.py")

# `fleet-quota`'s `(CLAUDE_ACCOUNT,) + VENDOR_ACCOUNTS`, held as a literal:
# `fleet-config` loads this module for its validator, and loading `fleet-quota`
# from here would make a cycle. tests/test_review_slots.py asserts they agree.
POOLS = ("claude", "codex", "gemini", "muse")
REVIEW_SLOTS_MAX = 12
REVIEW_SLOTS_DEFAULT = 3
SETTING = "review_slots"

_SLOTS_DIR = "review-slots"
_SLOT_WANTED_FILE = "review-slot-wanted"
# Two of the 300 s launchd StartInterval in launchd/org.eunomia.mopsus.plist,
# plus 60 s: a mopsus that stopped running stops holding the queue back.
SLOT_WANTED_FRESH_SECONDS = 660

_FCONFIG = None


def _fconfig():
    """`bin/fleet-config`, loaded on first use. Never at import: it loads this
    module for `POOLS`."""
    global _FCONFIG
    if _FCONFIG is None:
        _FCONFIG = _load("fleet_config_for_reviewslots", BIN / "fleet-config")
    return _FCONFIG


# --- sizes -------------------------------------------------------------------


def default_value():
    return ",".join(f"{p}={REVIEW_SLOTS_DEFAULT}" for p in POOLS)


def parse(value):
    """{pool: n} from a `review_slots` string; a pool it does not name takes
    REVIEW_SLOTS_DEFAULT, so a row written before a pool existed still reads."""
    out = {p: REVIEW_SLOTS_DEFAULT for p in POOLS}
    for piece in (value or "").split(","):
        name, eq, n = piece.strip().partition("=")
        if eq and name in out and n.isdigit():
            out[name] = int(n)
    return out


def sizes(db=None):
    """{pool: n}, resolved through fleet-config like every other fleet key."""
    fc = _fconfig()
    fallback, source = fc._env_fallback(SETTING)
    value, _src, _at = fc.resolve_setting(SETTING, fallback, source,
                                          db_path=str(db) if db else None)
    return parse(value)


# --- the slot files ----------------------------------------------------------


def _slot_path(pool, i):
    return lib.fleet_dir() / "locks" / _SLOTS_DIR / f"{pool}.{i}.lock"


def _try_lock(pool, i, create=True):
    """An open fd holding slot `i` of `pool`, or None when it is taken (or, with
    `create=False`, when its file does not exist)."""
    path = _slot_path(pool, i)
    if create:
        path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, (os.O_CREAT if create else 0) | os.O_RDWR, 0o644)
    except FileNotFoundError:
        if create:
            raise
        return None
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None
    return fd


def record_holder(fd, pid=None):
    """Write the holder's pid into its slot file. `free()` reads these instead of
    probing the lock, so counting never takes a slot lock that a concurrent
    `acquire` could then miss. A child that inherited the fd rewrites it with its
    own pid."""
    try:
        os.ftruncate(fd, 0)
        os.pwrite(fd, str(pid or os.getpid()).encode(), 0)
    except OSError:
        pass


def clear_holder(fd):
    try:
        os.ftruncate(fd, 0)
    except OSError:
        pass


def _recorded_live(pool, i):
    """True when slot `i`'s file names a live pid AND its lock is still held.
    Advice only: a holder not yet recorded shows free, and `acquire` decides.
    The lock check is what a recycled pid cannot fake: a holder that died left
    its pid in the file, and the OS may hand that pid to an unrelated process, but
    the dead holder's lock is gone. It runs only for a slot that already looks
    held, so the instant it takes the lock can at worst make one concurrent
    `acquire` miss on a slot that was free anyway."""
    try:
        pid = int(_slot_path(pool, i).read_text().strip())
    except (OSError, ValueError):
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        pass
    fd = _try_lock(pool, i, create=False)
    if fd is None:
        return True                       # the lock is held (or the file is gone)
    clear_holder(fd)                      # stale: a dead holder's pid, recycled
    fcntl.flock(fd, fcntl.LOCK_UN)
    os.close(fd)
    return False


def _room_beside(pool, n, got, above):
    """After taking slot `got` while `above` holders from a larger size still run:
    whether the pool's total, them and every holder within `n` and this one,
    stays within `n`. Runs only while a shrink is draining; probing the other
    slots can at worst make a concurrent acquire miss, never overspend."""
    busy = 1
    for j in range(n):
        if j == got[0]:
            continue
        fd = _try_lock(pool, j)
        if fd is None:
            busy += 1
        else:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)
    return busy + above <= n


def _held_above(pool, size):
    """How many slots at indices >= `size` are held now: holders that began under
    a larger `review_slots`. They still count toward the pool, so a shrink never
    lets concurrency exceed the new size. Probes only files that exist, and
    releases at once what it locks (nothing acquires above `size`, so the only
    contender is another acquire's own probe, which errs toward a miss)."""
    n = 0
    for i in range(size, REVIEW_SLOTS_MAX):
        if not _slot_path(pool, i).exists():
            continue
        fd = _try_lock(pool, i, create=False)
        if fd is None:
            n += 1
        else:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)
    return n


class Held:
    """Slots taken by one `acquire`. A context manager; `release()` unlocks and
    closes every fd and is safe to call twice."""

    def __init__(self, fds, slots):
        self.fds = list(fds)
        self.slots = dict(slots)          # pool -> slot index

    def __bool__(self):
        return True

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.release()

    def release(self):
        fds, self.fds = self.fds, []
        for fd in fds:
            clear_holder(fd)
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
            try:
                os.close(fd)
            except OSError:
                pass

    def hand_off(self):
        """Close this process's copies WITHOUT unlocking: a child that inherited
        the fds holds the locks (flock locks the open file description)."""
        fds, self.fds = self.fds, []
        for fd in fds:
            try:
                os.close(fd)
            except OSError:
                pass


class Miss:
    """`acquire` found no free slot in `full`, and holds nothing."""

    def __init__(self, full):
        self.full = list(full)

    def __bool__(self):
        return False


def acquire(pools, db=None):
    """One slot in every pool of `pools`, or none. Never blocks, never sleeps.
    A miss releases whatever this call took, after checking every pool, so
    `Miss.full` names all of the full ones."""
    wanted = sorted(set(pools))
    if not wanted:
        return Held([], {})
    size = sizes(db)
    fds, slots, full = [], {}, []
    try:
        for pool in wanted:
            n = size.get(pool, REVIEW_SLOTS_DEFAULT)
            above = _held_above(pool, n)
            got = None
            for i in range(n):
                fd = _try_lock(pool, i)
                if fd is not None:
                    got = (i, fd)
                    break
            if got is not None and above and not _room_beside(pool, n, got, above):
                # Holders above a shrunk size still count toward the pool.
                Held([got[1]], {}).release()
                got = None
            if got is None:
                full.append(pool)
            else:
                record_holder(got[1])
                slots[pool] = got[0]
                fds.append(got[1])
    except BaseException:
        Held(fds, slots).release()      # opening a later slot raised: free the earlier ones
        raise
    if full:
        Held(fds, slots).release()
        return Miss(full)
    return Held(fds, slots)


def free(pool, db=None):
    """Free slots in `pool` now, read from the holders' recorded pids and never
    by locking a slot: a probe that took a slot lock, even for an instant, could
    make a concurrent `acquire` miss. Advice for skipping work, never the
    decision to spend: only `acquire` decides."""
    n = sizes(db).get(pool, REVIEW_SLOTS_DEFAULT)
    busy = sum(1 for i in range(REVIEW_SLOTS_MAX) if _recorded_live(pool, i))
    return max(0, n - busy)


# --- which pools a spend needs -----------------------------------------------


def pools_for_seats(con, repo, position, ordinals, orch, fmodels):
    """The set of pools a review of `ordinals` at `position` may spend. A seat
    whose runner is not known until it runs takes every pool it could resolve
    to; one that cannot be placed takes every pool (`seat_spend`'s
    `SEAT_UNKNOWN`, the safe side)."""
    every = set(POOLS)
    unknown = getattr(orch, "SEAT_UNKNOWN", "?")
    pools = set()

    def account_pools(name):
        runner = orch.RUNNERS.get(name)
        if runner is None:
            return every
        acct = orch.runner_account(runner, repo, position)
        if acct is None:
            return set()
        if acct == unknown or acct not in POOLS:
            return every
        return {acct}

    for ordinal in ordinals:
        try:
            name, _layer = fmodels.resolve(con, repo, position, ordinal)
            if name is None:
                pools |= every
                continue
            parsed = fmodels.parse_auto_value(name)
            if parsed is None:
                names = {name}
            else:
                res = fmodels.resolve_auto(None, repo, position, ordinal, parsed[0],
                                           preferred=parsed[1], launch=False)
                if res["runner"] is None:
                    continue                 # a held Auto slot runs nothing
                names = {res["runner"]}
                names |= {n for n, ok, _why in
                          fmodels.auto_members(parsed[0], position, repo, ordinal) if ok}
            for n in names:
                pools |= account_pools(n)
        except Exception:                                    # noqa: BLE001
            pools |= every
        if pools >= every:
            break
    return pools


def pool_for_scope(scope):
    """The pools a gate probe for `scope` takes. mopsus probes only `session`,
    `weekly` and `model:*`, all through a Claude login; anything else is the
    safe side."""
    if scope in ("session", "weekly") or (isinstance(scope, str)
                                          and scope.startswith("model:")):
        return {"claude"}
    return set(POOLS)


# --- the "mopsus wants a slot" marker (plan 0259 D3, now per pool) -----------
#
# Advice for plan 0258's review queue, never a lock: mopsus still takes its
# slots non-blocking and never waits on them. The queue reads the marker only
# to leave a job waiting for a while. The drain lock and the families-refresh
# lock are separate files and never write it.


def slot_wanted_path():
    return lib.fleet_dir() / "locks" / _SLOT_WANTED_FILE


def write_slot_wanted(waiting, pools):
    path = slot_wanted_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps({"at": lib.ts(lib.now_utc()), "waiting": list(waiting),
                               "pools": sorted(set(pools))}))
    os.replace(tmp, path)


def clear_slot_wanted():
    slot_wanted_path().unlink(missing_ok=True)


def wanted_pools():
    """The pools a fresh marker names; an empty set when there is no fresh
    marker. A marker with no `pools` key (an older mopsus) names every pool."""
    path = slot_wanted_path()
    try:
        fresh = time.time() - path.stat().st_mtime < SLOT_WANTED_FRESH_SECONDS
    except OSError:
        return set()
    if not fresh:
        return set()
    try:
        body = json.loads(path.read_text())
        named = body.get("pools") if isinstance(body, dict) else None
    except (OSError, ValueError):
        named = None
    if not isinstance(named, list):
        return set(POOLS)
    return {p for p in named if p in POOLS}


def review_slot_wanted():
    """True while a fresh marker names any pool."""
    return bool(wanted_pools())


def slot_wanted(pool):
    return pool in wanted_pools()


# --- the reason a job waiting for a slot carries -----------------------------

SLOT_WAIT_PREFIX = "waiting for a review slot: "
FAIRNESS_SUFFIX = "; behind an older job"
_WAIT_RE = re.compile(re.escape(SLOT_WAIT_PREFIX) + r"([a-z0-9,]*); needs ([a-z0-9,]*)"
                      f"({re.escape(FAIRNESS_SUFFIX)})?")


def slot_wait_reason(blocked, needs, fairness=False):
    """`fairness=True` marks a job that never missed on its own: it waits only
    because an older job needs a pool it needs. The pass must not let it reserve
    pools on later passes (it persists in the reason, the only state a wait has)."""
    return (f"{SLOT_WAIT_PREFIX}{','.join(sorted(set(blocked)))}"
            f"; needs {','.join(sorted(set(needs)))}"
            f"{FAIRNESS_SUFFIX if fairness else ''}")


def is_fairness_wait(reason):
    m = _WAIT_RE.fullmatch(reason or "")
    return bool(m and m.group(3))


def parse_slot_wait(reason):
    """(blocked, needs) as sets, or None for any other reason."""
    m = _WAIT_RE.fullmatch(reason or "")
    if not m:
        return None
    return ({p for p in m.group(1).split(",") if p},
            {p for p in m.group(2).split(",") if p})

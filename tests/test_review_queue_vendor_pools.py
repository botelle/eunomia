"""Plan 0320 D3/D6: the review queue takes a slot in each vendor account's pool
and runs its spends in parallel.

The real `bin/fleet-plan-review` check and spend steps, the real
`bin/fleet-depsd` pass and the real slot files; the forge, the leases and
`dispatch_review` are stood in (the fake dispatcher blocks until released, so a
spend is still running while the test looks). Seats are real `repo_model` rows:
`sub-opus` spends the `claude` pool, `sub-codex` the `codex` pool.
"""
import threading
import time

import pytest

from test_plan_review_queue import fpr, world  # noqa: F401  (world: fixture)
from test_review_queue_every_pr import (  # noqa: F401  (stage: fixture)
    GREEN, _load_depsd, sha, stage)

WAIT = 15
BASE = 1_000_000.0           # created_at of job n is BASE + n: arrival order, exactly


@pytest.fixture
def pools(stage, monkeypatch):                                          # noqa: F811
    p = _Pools()
    p.stage, p.world, p.mp = stage, stage.world, monkeypatch
    p.depsd = _load_depsd()
    monkeypatch.setattr(p.depsd, "planreview", fpr)
    p.rs = fpr.reviewslots
    p.gate = threading.Event()
    p.gate.set()                                  # open: a dispatch returns at once
    p.running = []                                # prs whose dispatch is in flight
    p.dispatched = []
    p.size(3)

    # The fake forge is a JSON file: make every read and write whole under threads.
    forge = stage.world.forge
    lock = threading.RLock()
    for name in ("_read", "_write", "add_review", "get_pull", "list_pull_files",
                 "get_commit_status", "list_reviews"):
        real = getattr(forge, name)
        monkeypatch.setattr(forge, name,
                            lambda *a, _real=real, **k: _locked(lock, _real, *a, **k))

    orch = fpr._orch_mod()

    def dispatch_review(repo, pr, head, plan_path, log=None, timeout=None):
        p.running.append(pr)
        p.dispatched.append(pr)
        try:
            if not p.gate.wait(WAIT):
                return False, "the test never opened the gate"
            if p.boom:
                raise RuntimeError("simulated crash mid-spend")
            for account in p.accounts_of(repo):
                forge.add_review(repo, pr, head, login=account)
            return True, ""
        finally:
            p.running.remove(pr)

    p.boom = False
    real_acquire = p.rs.acquire

    def spy(pools_, db=None):
        if p.in_pass:
            p.acquires.append(set(pools_))
        return real_acquire(pools_, db)

    monkeypatch.setattr(p.rs, "acquire", spy)
    monkeypatch.setattr(orch, "dispatch_review", dispatch_review)
    monkeypatch.setattr(orch, "review_quota_hold", lambda repo, position: None)
    return p


def _locked(lock, fn, *a, **k):
    with lock:
        return fn(*a, **k)


class _Pools:
    REPOS = {"operator/cl": ["sub-opus"], "operator/cx": ["sub-codex"],
             "operator/both": ["sub-opus", "sub-codex"],
             "operator/api": ["api-sonnet"], "operator/gm": ["sub-antigravity"],
             "operator/cg": ["sub-opus", "sub-antigravity"]}
    ACCOUNTS = ["revbot", "rev2bot"]

    def __init__(self):
        self.jobs = {}                            # pr -> job id
        self.n = 0
        self.held = []                            # slots the test itself holds
        self.ctx = None
        self.in_pass = False
        self.acquires = []                        # what the QUEUE asked for, pass by pass

    # -- the world
    def size(self, n=None, **per):
        sizes = {p: (n if n is not None else self.rs.REVIEW_SLOTS_DEFAULT) for p in self.rs.POOLS}
        sizes.update(per)
        self.mp.setattr(self.rs, "sizes", lambda db=None: dict(sizes))
        self.mp.setattr(self.stage.mopsus.reviewslots, "sizes", lambda db=None: dict(sizes))

    def accounts_of(self, repo):
        return self.ACCOUNTS[:len(self.REPOS[repo])]

    def repos(self):
        conf = self.world.tmp_path / "repos.conf"
        conf.write_text("".join(f"repo: {r}\n" for r in self.REPOS))
        con = self.world.connect()
        con.execute("CREATE TABLE IF NOT EXISTS repo_model (repo TEXT, position TEXT, "
                    "ordinal INTEGER, runner TEXT, disabled INTEGER DEFAULT 0)")
        for repo, runners in self.REPOS.items():
            for position in ("code_reviewer", "plan_reviewer"):
                for ordinal, runner in enumerate(runners, 1):
                    con.execute("INSERT INTO repo_model VALUES (?,?,?,?,0)",
                                (repo, position, ordinal, runner))
        con.commit()
        con.close()

    def job(self, repo, pr):
        if not (self.world.tmp_path / "repos.conf").read_text().count("operator/both"):
            self.repos()
        self.n += 1
        head = sha(pr)
        forge = self.world.forge
        s = forge._read()
        s["pulls"][f"{repo}#{pr}"] = {
            "number": pr, "state": "open", "draft": False, "merged": False,
            "title": "t", "body": "", "user": {"login": "someone"},
            "head": {"sha": head, "ref": "feat/x"}}
        s["files"][f"{repo}#{pr}"] = [{"filename": "bin/x", "status": "modified"}]
        s["ci"][f"{repo}@{head}"] = {"state": "", "statuses": GREEN}
        forge._write(s)
        con = self.world.connect()
        job_id, _ = fpr._enqueue(con, repo, pr, head)
        con.execute("UPDATE plan_review_job SET created_at=?, updated_at=? WHERE id=?",
                    (BASE + self.n, BASE + self.n, job_id))
        con.commit()
        con.close()
        self.jobs[pr] = job_id
        return job_id

    def row(self, pr):
        con = self.world.connect()
        try:
            return con.execute("SELECT state, reason, attempts FROM plan_review_job WHERE id=?",
                               (self.jobs[pr],)).fetchone()
        finally:
            con.close()

    def actions(self, pr):
        con = self.world.connect()
        try:
            return [a for (a,) in con.execute(
                "SELECT action FROM plan_review_job_change WHERE job_id=? ORDER BY created_at, rowid",
                (self.jobs[pr],))]
        finally:
            con.close()

    def waits_on(self, pr):
        state, reason, _ = self.row(pr)
        parsed = self.rs.parse_slot_wait(reason)
        assert state == "queued" and parsed, (pr, state, reason)
        return parsed

    # -- slots the test holds itself
    def hold(self, pool):
        got = self.rs.acquire({pool})
        assert got, f"{pool} had no free slot to hold"
        self.held.append(got)
        return got

    def fill(self, pool):
        while self.rs.free(pool):
            self.hold(pool)

    # -- the pass
    def new_ctx(self):
        self.ctx = self.depsd._Ctx(str(self.world.db), "127.0.0.1")
        return self.ctx

    def run_pass(self, **kw):
        ctx = self.ctx or self.new_ctx()
        ctx.pass_started()
        self.in_pass = True
        try:
            self.depsd._run_plan_review_worker(str(self.world.db), ctx=ctx, **kw)
        finally:
            self.in_pass = False
            ctx.pass_ended()

    def until(self, what, cond):
        end = time.time() + WAIT
        while time.time() < end:
            if cond():
                return
            time.sleep(0.01)
        raise AssertionError(f"timed out waiting for {what}")

    def idle(self):
        self.gate.set()
        self.until("every spend to end", lambda: self.ctx.spend_count == 0)


@pytest.fixture(autouse=True)
def _release(request):
    yield
    p = request.node.funcargs.get("pools")
    if p is not None:
        p.gate.set()
        for h in p.held:
            h.release()


# ------------------------------------------------------------ parallel claims

def test_one_pass_starts_exactly_as_many_spends_as_the_pool_has_slots(pools):
    pools.gate.clear()
    for pr in range(1, 6):
        pools.job("operator/cx", pr)
    pools.run_pass()
    pools.until("three dispatches", lambda: len(pools.running) == 3)
    assert pools.ctx.spend_count == 3
    assert sorted(pools.running) == [1, 2, 3]
    for pr in (4, 5):
        blocked, needs = pools.waits_on(pr)           # `queued`, never `held`
        assert blocked == needs == {"codex"}
        assert pools.row(pr)[2] == 0                  # no attempt bump
        assert "hold" not in pools.actions(pr)
    pools.idle()
    assert [pools.row(pr)[0] for pr in (1, 2, 3)] == ["done"] * 3


def test_a_waiting_job_is_never_held_and_is_not_claimed_again_while_it_waits(pools):
    pools.gate.clear()
    for pr in range(1, 6):
        pools.job("operator/cx", pr)
    pools.run_pass()
    pools.until("three dispatches", lambda: len(pools.running) == 3)
    before = {pr: (pools.row(pr), pools.actions(pr)) for pr in (4, 5)}
    pools.run_pass()                                  # the three spends still block
    for pr in (4, 5):
        assert (pools.row(pr), pools.actions(pr)) == before[pr]
        assert "already attempted once this pass" not in pools.row(pr)[1]
        assert pools.actions(pr).count("claim") == 1  # claimed once, in the first pass
    assert pools.ctx.spend_count == 3
    pools.idle()


def test_a_waiting_job_whose_slot_frees_is_dispatched(pools):
    pools.gate.clear()
    pools.fill("codex")
    pools.job("operator/cx", 1)
    pools.run_pass()
    pools.waits_on(1)
    pools.held.pop().release()                        # a codex slot frees
    pools.run_pass()
    pools.until("the job's spend", lambda: pools.running == [1])
    assert pools.row(1)[0] == "claimed"
    pools.idle()
    assert pools.row(1)[0] == "done"


# ---------------------------------------------------------- exclude and only

def test_claim_exclude_and_only_and_peek(pools):
    for pr in (1, 2, 3):
        pools.job("operator/cl", pr)
    con = pools.world.connect()

    def snapshot():
        return (con.execute("SELECT id, state, reason, updated_at FROM plan_review_job "
                            "ORDER BY id").fetchall(),
                con.execute("SELECT COUNT(*) FROM plan_review_job_change").fetchone())

    before = snapshot()
    peeked = fpr._peek_jobs(con, 3600, exclude={pools.jobs[1]}, limit=2)
    assert [j["id"] for j in peeked] == [pools.jobs[2], pools.jobs[3]]
    assert snapshot() == before                       # a peek writes nothing

    won = fpr._claim_jobs(con, "h", 1, 3600, exclude={pools.jobs[1]})
    assert [j["id"] for j in won] == [pools.jobs[2]]  # the oldest is excluded, so never claimed
    assert pools.row(1)[0] == "queued"

    assert [j["id"] for j in fpr._claim_jobs(con, "h", 1, 3600, only=pools.jobs[3])] \
        == [pools.jobs[3]]
    assert fpr._claim_jobs(con, "h", 1, 3600, only=pools.jobs[3]) == []   # claimed by now
    assert fpr._claim_jobs(con, "h", 1, 3600, only="no-such-id") == []
    assert fpr._claim_jobs(con, "h", 5, 3600, exclude={pools.jobs[1]}) == []


def test_a_queued_job_keeps_its_place_by_arrival_and_a_held_one_sinks(pools):
    for pr in (1, 2, 3):
        pools.job("operator/cl", pr)
    con = pools.world.connect()
    # job 1 is waiting for a slot: queued, touched just now. Job 2 was held long ago.
    con.execute("UPDATE plan_review_job SET updated_at=? WHERE id=?",
                (time.time(), pools.jobs[1]))
    con.execute("UPDATE plan_review_job SET state='held', updated_at=? WHERE id=?",
                (BASE + 100, pools.jobs[2]))
    con.commit()
    assert [j["id"] for j in fpr._peek_jobs(con, 3600, limit=3)] \
        == [pools.jobs[1], pools.jobs[3], pools.jobs[2]]


# ----------------------------------------------------------- every ordinal

def test_a_seat_holding_a_comment_still_holds_its_pool(pools):
    pools.size(claude=1)
    pools.hold("claude")                              # the claude pool is full
    pools.job("operator/both", 1)
    # ordinal 1 (claude) already has a COMMENT at the head; only ordinal 2 (codex) is pending
    pools.world.forge.add_review("operator/both", 1, sha(1), login="revbot",
                                 review_state="COMMENT")
    pools.run_pass()
    blocked, needs = pools.waits_on(1)
    assert blocked == {"claude"} and needs == {"claude", "codex"}
    assert pools.dispatched == []
    assert pools.rs.free("codex") == 3                # and nothing of codex's was kept


# ------------------------------------------------- independence of the pools

@pytest.mark.parametrize("order", ["codex first", "codex after a waiting claude job"])
def test_a_full_pool_holds_only_the_jobs_that_need_it(pools, order):
    pools.size(claude=1)
    pools.hold("claude")
    pools.gate.clear()
    if order == "codex first":
        pools.job("operator/cx", 1)
        pools.job("operator/both", 2)
    else:
        pools.job("operator/cl", 1)                    # waits, and older than the codex job
        pools.job("operator/cx", 2)
        pools.job("operator/both", 3)
    pools.run_pass()
    pools.until("the codex job's spend", lambda: len(pools.running) == 1)
    codex_pr = 1 if order == "codex first" else 2
    assert pools.running == [codex_pr]
    for pr in set(pools.jobs) - {codex_pr}:
        blocked, _needs = pools.waits_on(pr)
        assert "claude" in blocked
    both_pr = max(pools.jobs)
    assert pools.waits_on(both_pr) == ({"claude"}, {"claude", "codex"})
    pools.idle()


def test_a_job_that_misses_on_one_pool_keeps_nothing_in_the_other(pools):
    pools.size(claude=1)
    pools.hold("claude")
    pools.job("operator/both", 1)
    pools.run_pass()
    pools.waits_on(1)
    assert pools.rs.free("codex") == 3


# ----------------------------------------------------------------- fairness

def test_an_older_two_pool_job_is_not_overtaken_by_a_younger_one_pool_job(pools):
    pools.size(claude=1, codex=1)
    pools.hold("claude")
    pools.job("operator/both", 1)                      # older: needs claude and codex
    pools.job("operator/cl", 2)                        # younger: claude only
    pools.run_pass()
    assert pools.acquires == [{"claude", "codex"}]    # the younger job never asked for a slot
    assert pools.waits_on(1) == ({"claude"}, {"claude", "codex"})
    assert pools.waits_on(2) == ({"claude"}, {"claude"})
    pools.gate.clear()
    pools.held.pop().release()                        # the claude slot frees
    pools.run_pass()
    pools.until("the older job's spend", lambda: pools.running == [1])
    assert pools.row(2)[0] == "queued"                # still waiting behind it
    pools.idle()
    assert pools.dispatched == [1]


def test_fairness_across_alternating_pools(pools):
    pools.size(claude=1, codex=1)
    claude, codex = pools.hold("claude"), pools.hold("codex")
    pools.held.clear()
    pools.job("operator/both", 1)                      # the older job: both pools
    younger = []

    def arrive(repo):
        pr = 10 + len(younger)
        younger.append(pr)
        pools.job(repo, pr)

    # Round 0: both pools full; the older job waits, and younger jobs arriving
    # behind it are not claimed ahead of it.
    pools.run_pass()
    arrive("operator/cx")
    arrive("operator/cl")
    pools.run_pass()
    for pr in younger:
        assert pools.row(pr)[0] == "queued"

    # Alternate: codex frees while claude is full, then claude frees while codex
    # is full, with a younger job arriving each time.
    codex.release()
    arrive("operator/cx")
    pools.run_pass()
    codex = pools.hold("codex")
    pools.held.clear()
    claude.release()
    arrive("operator/cl")
    pools.run_pass()
    codex.release()
    claude = pools.hold("claude")
    pools.held.clear()
    arrive("operator/cx")
    pools.run_pass()
    assert pools.dispatched == [], "a younger job took a slot while the older one waited"
    assert pools.acquires and all(a == {"claude", "codex"} for a in pools.acquires), pools.acquires

    # Both are free now: the older job is dispatched first, and alone.
    claude.release()
    pools.gate.clear()
    pools.run_pass()
    pools.until("the older job's spend", lambda: pools.running == [1])
    assert pools.dispatched == [1]
    for pr in younger:
        assert pools.row(pr)[0] == "queued"
    pools.idle()


# --------------------------------------------------------- a closed gate

def test_a_closed_gate_holds_the_job_and_takes_no_slot(pools):
    orch = fpr._orch_mod()
    pools.mp.setattr(orch, "review_quota_hold",
                     lambda repo, position: "held: vendor:codex closed until unknown (seat x)")
    pools.job("operator/cx", 1)
    pools.run_pass()
    state, reason, attempts = pools.row(1)
    assert state == "held" and reason.startswith("held: vendor:codex closed")
    assert attempts == 0 and pools.dispatched == []
    assert pools.rs.free("codex") == 3                # a free slot is never permission to spend


# ------------------------------------------------------------- freshness

def test_each_job_is_claimed_immediately_before_its_own_check(pools):
    events = []
    real_claim, real_check = fpr._claim_jobs, fpr._check_one

    def claim(con, holder, limit, ttl, **kw):
        won = real_claim(con, holder, limit, ttl, **kw)
        for j in won:
            events.append(("claim", j["pr"], j["claimed_at"]))
        return won

    def check(con, job, holder, **kw):
        events.append(("check", job["pr"], time.time()))
        try:
            return real_check(con, job, holder, **kw)
        finally:
            events.append(("checked", job["pr"], time.time()))

    pools.mp.setattr(fpr, "_claim_jobs", claim)
    pools.mp.setattr(fpr, "_check_one", check)
    for pr in (1, 2, 3):
        pools.job("operator/cx", pr)
    pools.run_pass()
    pools.idle()
    assert [(k, pr) for k, pr, _ in events] == [
        ("claim", 1), ("check", 1), ("checked", 1),
        ("claim", 2), ("check", 2), ("checked", 2),
        ("claim", 3), ("check", 3), ("checked", 3)]
    claimed = {pr: at for k, pr, at in events if k == "claim"}
    started = {pr: at for k, pr, at in events if k == "check"}
    assert all(0 <= started[pr] - claimed[pr] < 2 for pr in claimed)


# -------------------------------------------------------- spend thread end

def test_a_spend_thread_that_raises_releases_its_slots_and_holds_the_job(pools):
    pools.boom = True
    pools.job("operator/cx", 1)
    pools.run_pass()
    pools.idle()
    state, reason, _ = pools.row(1)
    assert state == "held" and "RuntimeError" in reason
    assert pools.rs.free("codex") == 3


def test_every_spend_ending_sets_review_dirty(pools):
    pools.gate.clear()
    pools.job("operator/cx", 1)
    ctx = pools.new_ctx()
    pools.run_pass()
    pools.until("the dispatch", lambda: pools.running == [1])
    ctx.review_dirty.clear()
    pools.gate.set()
    pools.until("review_dirty", ctx.review_dirty.is_set)


def test_review_busy_outlives_the_pass_and_clears_with_the_last_spend(pools):
    pools.gate.clear()
    pools.job("operator/cx", 1)
    pools.job("operator/cx", 2)
    ctx = pools.new_ctx()
    pools.run_pass()                                  # the pass has returned
    pools.until("two dispatches", lambda: len(pools.running) == 2)
    assert not ctx.pass_running and ctx.review_busy.is_set()
    pools.gate.set()
    pools.until("the spends to end", lambda: ctx.spend_count == 0)
    assert not ctx.review_busy.is_set()


def test_review_busy_stays_set_for_a_pass_with_no_spends_until_it_returns(pools):
    ctx = pools.new_ctx()
    ctx.pass_started()
    assert ctx.review_busy.is_set()
    ctx.pass_ended()
    assert not ctx.review_busy.is_set()


# ---------------------------------------------------------- the restart

def _restarter(pools, decision):
    d = pools.depsd
    w = pools.mp
    w.setattr(d.watch, "_watcher_worktree", lambda: ("/wt", "old"))
    w.setattr(d.watch, "_restart_check", lambda wt, head, dry_run=False: (decision, "m"))
    w.setattr(d.watch, "_launched_still_running", lambda: False)
    w.setattr(d, "warn", lambda msg: None)
    sr = d._SelfRestart(60, 0.0)
    sr._head = lambda: "new"
    return sr


def test_an_admitted_restart_starts_nothing_and_runs_once_the_spends_end(pools):
    pools.gate.clear()
    pools.job("operator/cx", 1)
    ctx = pools.new_ctx()
    pools.run_pass()
    pools.until("the dispatch", lambda: pools.running == [1])
    sr = _restarter(pools, "restart")
    assert sr.step(ctx, 1000.0, True) is False        # busy: not yet
    assert ctx.restart_pending
    pools.job("operator/cx", 2)
    pools.run_pass()                                  # claims no job, starts no spend
    assert pools.row(2)[0] == "queued" and pools.actions(2) == ["enqueue"]
    assert pools.dispatched == [1] and ctx.spend_count == 1
    pools.idle()
    assert not ctx.review_busy.is_set()
    assert sr.step(ctx, 1001.0, False) is True
    for pr in (1, 2):
        assert pools.row(pr)[0] in ("done", "queued")  # none left `claimed` or `held`


def test_a_declined_restart_leaves_the_pass_starting_spends_pass_after_pass(pools):
    ctx = pools.new_ctx()
    sr = _restarter(pools, "declined")
    for n, pr in enumerate((1, 2, 3)):
        assert sr.step(ctx, 1000.0 + 1000 * n, True) is False
        assert not ctx.restart_pending
        pools.job("operator/cx", pr)
        pools.run_pass()
        pools.idle()
        assert pools.row(pr)[0] == "done"
    assert pools.dispatched == [1, 2, 3]


def test_a_job_that_needs_no_pool_dispatches_while_every_pool_is_full(pools):
    pools.size(1)
    for pool in pools.rs.POOLS:
        pools.hold(pool)
    pools.gate.clear()
    pools.job("operator/cl", 1)                    # waits: claude is full
    pools.job("operator/api", 2)                   # an API-key seat spends no subscription
    pools.run_pass()
    pools.until("the api job's dispatch", lambda: pools.running == [2])
    assert pools.waits_on(1)[0] == {"claude"}
    pools.idle()


def test_a_fairness_only_wait_reserves_nothing_on_later_passes(pools):
    pools.size(1)
    pools.hold("claude")
    pools.gate.clear()
    pools.job("operator/cl", 1)                    # older: waits on claude on its own
    pools.job("operator/cg", 2)                    # {claude, gemini}: waits only behind job 1
    pools.run_pass()
    blocked, needs = pools.waits_on(2)
    assert blocked == {"claude"} and needs == {"claude", "gemini"}
    assert pools.rs.is_fairness_wait(pools.row(2)[1])
    assert not pools.rs.is_fairness_wait(pools.row(1)[1])
    pools.job("operator/gm", 3)                    # gemini only, and gemini is free
    pools.run_pass()
    pools.until("the gemini job's dispatch", lambda: pools.running == [3])
    pools.idle()

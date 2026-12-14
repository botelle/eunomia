"""Plan 0258: the review queue takes every pull request, not only plan filings.

The forge, the leases and `dispatch_review` are stood in; everything else is the
real `bin/fleet-plan-review`, `bin/fleet-depsd` enqueue paths and `bin/mopsus`
(its slot, its marker, its account rule and its `held_review_queue`).
"""
import importlib.machinery
import importlib.util
import json
import os
import sqlite3
import time
from pathlib import Path

import pytest

from test_plan_review_queue import FakeForge, fpr, world  # noqa: F401  (world: fixture)

BIN = Path(__file__).resolve().parent.parent / "bin"
REPO = "operator/x"
LANE_PLAN = "0001-x"
LANE_BRANCH = f"agent/tests/{LANE_PLAN}/sub-codex"


def _load_depsd():
    ldr = importlib.machinery.SourceFileLoader("fleet_depsd_0258", str(BIN / "fleet-depsd"))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("fleet_depsd_0258", ldr))
    ldr.exec_module(mod)
    return mod


# ---------------------------------------------------------------- the stage

class Stage:
    pass


@pytest.fixture
def stage(world, monkeypatch):                                        # noqa: F811
    """`world` (forge, db, repos.conf) with the real dispatcher command removed
    and `dispatch_review`, the lane seat, the cihost check and the leases
    stood in."""
    monkeypatch.delenv("FLEET_REVIEW_CMD", raising=False)
    st = Stage()
    st.world = world
    st.calls = []                       # (pr, timeout) per dispatch
    st.post = ["revbot"]          # accounts a dispatch posts a review for
    st.lane_seat = "lane_reviewer"
    st.cihost = set()                   # positions whose seat is a cihost runner
    st.leases = {}                      # (repo, plan) -> record
    st.lease_reads = []
    st.during_dispatch = None

    orch = fpr._orch_mod()
    mopsus = fpr._mopsus_mod()
    st.mopsus = mopsus

    def dispatch_review(repo, pr, sha, plan_path, log=None, timeout=None):
        st.calls.append((pr, timeout))
        if st.during_dispatch:
            st.during_dispatch()
        for account in st.post:
            world.forge.add_review(repo, pr, sha, login=account)
        return True, ""

    def dispatch_leases():
        st.lease_reads.append(1)
        return st.leases() if callable(st.leases) else st.leases

    monkeypatch.setattr(orch, "dispatch_review", dispatch_review)
    monkeypatch.setattr(orch, "_lane_review_seat", lambda repo: st.lane_seat)
    monkeypatch.setattr(orch, "_cihost_review_seat", lambda repo, position: position in st.cihost)
    monkeypatch.setattr(mopsus.fwatch, "dispatch_leases", dispatch_leases)
    monkeypatch.setattr(fpr.lib, "is_orphaned", lambda rec: bool(rec.get("orphan")))

    def put_pull(pr, head, *, files, branch="feat/x", user="someone", body="",
                 title="t", draft=False, ci=None):
        s = world.forge._read()
        s["pulls"][f"{REPO}#{pr}"] = {
            "number": pr, "state": "open", "draft": draft, "merged": False,
            "title": title, "body": body, "user": {"login": user},
            "head": {"sha": head, "ref": branch}}
        s["files"][f"{REPO}#{pr}"] = [{"filename": f, "status": "modified"} for f in files]
        if ci is not None:
            s["ci"][f"{REPO}@{head}"] = {"state": "", "statuses": ci}
        world.forge._write(s)

    def lane(pr, head, *, files=("tests/lane/a.py",), **kw):
        kw.setdefault("branch", LANE_BRANCH)
        kw.setdefault("user", "implbot")
        kw.setdefault("body", f"Tests-for: {LANE_PLAN}\n")
        kw.setdefault("title", "WIP: tests: x")
        kw.setdefault("draft", True)
        put_pull(pr, head, files=list(files), **kw)

    def seats(position, ordinals):
        con = world.connect()
        con.execute("CREATE TABLE IF NOT EXISTS repo_model (repo TEXT, position TEXT, "
                    "ordinal INTEGER, runner TEXT, disabled INTEGER DEFAULT 0)")
        for o in ordinals:
            con.execute("INSERT INTO repo_model VALUES (?,?,?,?,0)", (REPO, position, o, "sub-codex"))
        con.commit()
        con.close()

    def run(pr, head, **kw):
        con = world.connect()
        job_id, _ = fpr._enqueue(con, REPO, pr, head)
        out = run_job(con, job_id, **kw)
        con.close()
        return out

    def run_job(con, job_id, holder="w1", **kw):
        row = con.execute(
            "SELECT id, repo, pr, head_sha, state, reason, attempts, claimed_by, "
            "claimed_at FROM plan_review_job WHERE id=?", (job_id,)).fetchone()
        job = dict(zip(("id", "repo", "pr", "head_sha", "state", "reason", "attempts",
                        "claimed_by", "claimed_at"), row))
        assert fpr._transition(con, job_id, "claimed", actor=holder, action="claim",
                               claim=True, holder=holder, expect_states=fpr.OPEN_STATES,
                               claim_cutoff=0)
        job["state"], job["claimed_by"] = "claimed", holder
        fpr._dispatch_one(con, job, holder, **kw)
        return con.execute("SELECT state, reason FROM plan_review_job WHERE id=?",
                           (job_id,)).fetchone()

    st.put_pull, st.lane, st.seats, st.run, st.run_job = put_pull, lane, seats, run, run_job
    return st


def live(plan=LANE_PLAN):
    return {(REPO, plan): {"holder": "h", "state": "active"}}


def orphaned(plan=LANE_PLAN):
    return {(REPO, plan): {"holder": "h", "state": "active", "orphan": True}}


def sha(n):
    return f"{n:040x}"


GREEN = [{"context": "CI / tests", "status": "success"}]


# ------------------------------------------------------------ D1: eligibility

def test_a_code_pr_with_green_ci_and_no_lease_is_dispatched_at_code_reviewer(stage):
    stage.seats("code_reviewer", [1, 2])            # plan_reviewer has no row: only 1
    stage.post = ["revbot", "rev2bot"]
    stage.put_pull(10, sha(10), files=["bin/fleet-thing"], ci=GREEN)
    state, reason = stage.run(10, sha(10))
    assert state == "done" and "ordinal 2: approved" in reason   # code_reviewer's seats read
    assert [c[0] for c in stage.calls] == [10]


def test_a_lane_pr_with_no_ci_and_a_red_meeting_is_dispatched_at_the_lane_seat(stage):
    stage.seats("lane_reviewer", [1, 2])
    stage.seats("code_reviewer", [1])
    stage.post = ["revbot", "rev2bot"]
    stage.lane(11, sha(11), ci=[{"context": "eunomia/meeting", "status": "failure"}])
    state, reason = stage.run(11, sha(11))
    assert state == "done" and "ordinal 2: approved" in reason   # the lane seat's two seats
    assert len(stage.calls) == 1


@pytest.mark.parametrize("position", ["plan_reviewer", "code_reviewer", "lane_reviewer"])
def test_a_pr_reviewed_by_every_required_seat_ends_done_with_no_dispatch(stage, position):
    stage.seats(position, [1, 2])
    for account in ("revbot", "rev2bot"):
        stage.world.forge.add_review(REPO, 12, sha(12), login=account)
    if position == "lane_reviewer":
        stage.lane(12, sha(12), files=["plans/x.md"])
    else:
        stage.put_pull(12, sha(12), ci=GREEN,
                       files=["plans/x.md"] if position == "plan_reviewer" else ["bin/x"])
    state, reason = stage.run(12, sha(12))
    assert state == "done" and "ordinal 2: approved" in reason
    assert stage.calls == []


def test_with_active_ordinals_1_and_3_the_second_reviewer_account_is_awaited(stage):
    stage.seats("code_reviewer", [1, 3])
    stage.post = []
    stage.world.forge.add_review(REPO, 13, sha(13), login="revbot")
    stage.put_pull(13, sha(13), files=["bin/x"], ci=GREEN)
    state, reason = stage.run(13, sha(13))
    assert state == "held" and "ordinal(s) 3 still have no review" in reason
    con = stage.world.connect()
    accounts = fpr._accounts_for([1, 3], REPO, "code_reviewer", fpr._db_file(con))
    assert accounts == {1: "revbot", 3: "rev2bot"}
    reviews = [{"user": {"login": "revbot"}}]
    assert fpr._pending_ordinals(reviews, [1, 3], accounts) == [3]
    assert fpr._pending_ordinals(reviews + [{"user": {"login": "rev2bot"}}], [1, 3], accounts) == []


def test_a_markdown_only_lane_is_judged_at_the_lane_seat(stage):
    stage.seats("plan_reviewer", [1])
    stage.seats("lane_reviewer", [1, 2])
    stage.post = ["rev2bot"]
    stage.world.forge.add_review(REPO, 14, sha(14), login="revbot")
    stage.lane(14, sha(14), files=["docs/x.md"])
    state, reason = stage.run(14, sha(14))
    assert state == "done" and "ordinal 2: approved" in reason and len(stage.calls) == 1
    # the standing-review check reads the same seat: both stand, nothing is spent
    stage.calls.clear()
    stage.lane(15, sha(15), files=["docs/x.md"])
    for account in ("revbot", "rev2bot"):
        stage.world.forge.add_review(REPO, 15, sha(15), login=account)
    state, _ = stage.run(15, sha(15))
    assert state == "done" and stage.calls == []


def test_the_dispatch_timeout_follows_the_seat_and_the_claim_ttl_exceeds_both(stage):
    stage.put_pull(16, sha(16), files=["bin/x"], ci=GREEN)
    stage.run(16, sha(16))
    stage.cihost = {"code_reviewer"}
    stage.put_pull(17, sha(17), files=["bin/x"], ci=GREEN)
    stage.run(17, sha(17))
    assert stage.calls == [(16, 6000), (17, 9600)]
    assert fpr.default_claim_ttl() > 9600


# ------------------------------------------------------------ D2: live leases

@pytest.mark.parametrize("kind", ["lane", "code"])
def test_a_pr_whose_plan_has_a_live_lease_is_held_then_dispatched_once_it_ends(stage, kind):
    plan = LANE_PLAN if kind == "lane" else "0050-y"
    if kind == "lane":
        stage.lane(20, sha(20))
    else:
        stage.put_pull(20, sha(20), files=["bin/x"], user="implbot", ci=GREEN,
                       body=f"Plan: {plan}\n")
    stage.leases = live(plan)
    con = stage.world.connect()
    job_id, _ = fpr._enqueue(con, REPO, 20, sha(20))
    state, reason = stage.run_job(con, job_id)
    assert state == "held" and "live orchestrator lease" in reason
    assert stage.calls == []
    stage.leases = {}
    state, _ = stage.run_job(con, job_id)
    assert state == "done" and len(stage.calls) == 1


def test_an_orphaned_lease_does_not_hold(stage):
    stage.lane(21, sha(21))
    stage.leases = orphaned()
    state, _ = stage.run(21, sha(21))
    assert state == "done" and len(stage.calls) == 1


def test_a_lease_that_turns_live_between_the_check_and_the_slot_holds(stage):
    stage.lane(22, sha(22))
    stage.leases = lambda: {} if len(stage.lease_reads) <= 1 else live()
    state, reason = stage.run(22, sha(22))
    assert state == "held" and "live orchestrator lease" in reason
    assert len(stage.lease_reads) == 2 and stage.calls == []


def test_a_plan_filing_follows_the_lease_and_a_foreign_marker_holds_nothing(stage):
    body = "Plan: 0050-y\n"
    stage.put_pull(23, sha(23), files=["plans/0050-y.md"], user="implbot", body=body, ci=GREEN)
    state, _ = stage.run(23, sha(23))
    assert state == "done"                       # no lease: as before
    stage.put_pull(24, sha(24), files=["plans/0050-y.md"], user="implbot", body=body, ci=GREEN)
    stage.leases = live("0050-y")
    assert stage.run(24, sha(24))[0] == "held"
    # a `Plan:` line from an account outside the author role names no orchestrator
    stage.put_pull(25, sha(25), files=["bin/x"], user="mallory", body=body, ci=GREEN)
    assert stage.run(25, sha(25))[0] == "done"


# --------------------------------------------------- D3 / the quota hold

def test_the_quota_hold_is_asked_for_the_jobs_own_position(stage):
    asked = []

    def hold(repo, position):
        asked.append((repo, position))
        return "held: session closed"

    stage.put_pull(30, sha(30), files=["bin/x"], ci=GREEN)
    state, reason = stage.run(30, sha(30), quota_hold=hold)
    assert state == "held" and "closed" in reason and stage.calls == []
    stage.lane(31, sha(31))
    stage.run(31, sha(31), quota_hold=hold)
    assert asked == [(REPO, "code_reviewer"), (REPO, "lane_reviewer")]


def test_a_red_meeting_status_is_ignored_but_other_red_ci_still_holds(stage):
    verdict = lambda statuses: _ci(stage, statuses)                  # noqa: E731
    assert verdict([{"context": "eunomia/meeting", "status": "failure"}])[0] == "absent"
    assert verdict([{"context": "ci", "status": "failure"}])[0] == "red"


def _ci(stage, statuses):
    s = stage.world.forge._read()
    s["ci"][f"{REPO}@{sha(99)}"] = {"state": "", "statuses": statuses}
    stage.world.forge._write(s)
    return fpr.ci_verdict(stage.world.forge, REPO, sha(99))


# ----------------------------------------------------- D4: the tool-less rule

def test_a_lane_job_with_an_override_command_is_held(stage, monkeypatch):
    monkeypatch.setenv("FLEET_REVIEW_CMD", "true")
    stage.lane(40, sha(40))
    state, reason = stage.run(40, sha(40))
    assert state == "held" and "FLEET_REVIEW_CMD" in reason and stage.calls == []


def test_lane_files_on_another_branch_are_held_with_an_override_command(stage, monkeypatch):
    monkeypatch.setenv("FLEET_REVIEW_CMD", "true")
    stage.put_pull(41, sha(41), files=["tests/lane/x.py"], ci=GREEN)
    state, reason = stage.run(41, sha(41))
    assert state == "held" and "FLEET_REVIEW_CMD" in reason and stage.calls == []


def test_a_code_pr_is_not_held_by_an_override_command(stage, monkeypatch):
    monkeypatch.setenv("FLEET_REVIEW_CMD", "true")
    stage.put_pull(42, sha(42), files=["bin/x"], ci=GREEN)
    assert stage.run(42, sha(42))[0] == "done"


# -------------------------------------------------- enqueue paths and drafts

def _enqueue_paths(stage, monkeypatch):
    depsd = _load_depsd()
    monkeypatch.setattr(depsd.planreview, "_forge", lambda: stage.world.forge)
    monkeypatch.setattr(depsd.planreview.fleet_repo, "CONF", fpr.fleet_repo.CONF)

    def list_pulls(repo, state="open", page=1, limit=50, sort=None):
        rows = [b for k, b in sorted(stage.world.forge._read()["pulls"].items())
                if k.startswith(repo + "#") and b["state"] == state]
        return 200, rows[(page - 1) * limit:page * limit]

    stage.world.forge.list_pulls = list_pulls
    con = sqlite3.connect(str(stage.world.db))
    con.executescript(depsd.SCHEMA)
    con.commit()
    con.close()
    return depsd


def _rows(stage):
    con = stage.world.connect()
    rows = con.execute("SELECT pr, state FROM plan_review_job ORDER BY pr").fetchall()
    con.close()
    return rows


def test_a_webhook_delivery_for_a_code_pr_writes_one_row_and_a_repeat_none(stage, monkeypatch):
    depsd = _enqueue_paths(stage, monkeypatch)
    stage.put_pull(50, sha(50), files=["bin/x"])
    for _ in range(2):
        assert depsd._enqueue_plan_review(str(stage.world.db), REPO, 50, "t", "r") == "queued"
    assert _rows(stage) == [(50, "queued")]


def test_a_lane_draft_is_enqueued_by_both_paths_and_dispatched(stage, monkeypatch):
    depsd = _enqueue_paths(stage, monkeypatch)
    stage.lane(51, sha(51))                       # draft: true, `WIP: ` title
    stage.lane(52, sha(52))
    assert depsd._enqueue_plan_review(str(stage.world.db), REPO, 51, "t", "r") == "queued"
    depsd._reconcile_plan_reviews(str(stage.world.db))
    assert _rows(stage) == [(51, "queued"), (52, "queued")]
    con = stage.world.connect()
    jobs = fpr._claim_jobs(con, "w", 5, 3600)
    for job in jobs:
        fpr._dispatch_one(con, job, "w")
    assert sorted(c[0] for c in stage.calls) == [51, 52]


def _not_lanes(stage):
    stage.lane(60, sha(60), user="mallory")                      # author outside the role
    stage.lane(61, sha(61), body="no header here\n")             # no `Tests-for:` line
    stage.put_pull(62, sha(62), files=["bin/x"], draft=True, title="WIP: x")


def test_a_draft_that_is_not_a_lane_is_not_enqueued(stage, monkeypatch):
    depsd = _enqueue_paths(stage, monkeypatch)
    _not_lanes(stage)
    for pr in (60, 61, 62):
        assert depsd._enqueue_plan_review(str(stage.world.db), REPO, pr, "t", "r") == "ineligible"
    depsd._reconcile_plan_reviews(str(stage.world.db))
    assert _rows(stage) == []


def test_a_claimed_draft_that_is_not_a_lane_is_skipped(stage):
    _not_lanes(stage)
    for pr in (60, 61, 62):
        state, reason = stage.run(pr, sha(pr))
        assert state == "skipped" and "draft" in reason
    assert stage.calls == []


# -------------------------------------------------- D5: mopsus's marker

def _marker(stage):
    return stage.mopsus.reviewslots.slot_wanted_path()


def _write_marker(stage, age=0, pools=None):
    path = _marker(stage)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{}" if pools is None else json.dumps({"pools": pools}))
    if age:
        old = time.time() - age
        os.utime(path, (old, old))


def _every_slot_is_free(stage):
    rs = fpr.reviewslots
    return all(rs.free(p) == rs.REVIEW_SLOTS_DEFAULT for p in rs.POOLS)


def _one_slot_per_pool(stage, monkeypatch):
    sizes = lambda db=None: {p: 1 for p in fpr.reviewslots.POOLS}      # noqa: E731
    monkeypatch.setattr(fpr.reviewslots, "sizes", sizes)
    monkeypatch.setattr(stage.mopsus.reviewslots, "sizes", sizes)


def test_a_fresh_marker_leaves_the_job_waiting_and_no_slot_is_taken(stage):
    stage.put_pull(70, sha(70), files=["bin/x"], ci=GREEN)
    _write_marker(stage)                  # no `pools` key: an older mopsus names every pool
    state, reason = stage.run(70, sha(70))
    assert state == "queued"              # waiting for a slot is never `held`
    blocked, needs = fpr.reviewslots.parse_slot_wait(reason)
    assert blocked == needs and blocked
    assert stage.calls == [] and _every_slot_is_free(stage)


@pytest.mark.parametrize("age", [None, 100000])
def test_an_absent_or_stale_marker_does_not_hold(stage, age):
    stage.put_pull(71, sha(71), files=["bin/x"], ci=GREEN)
    if age:
        _write_marker(stage, age=age)
    assert stage.run(71, sha(71))[0] == "done"


def test_a_marker_naming_another_pool_does_not_hold(stage):
    stage.seats("code_reviewer", [1])                    # a codex seat
    stage.put_pull(75, sha(75), files=["bin/x"], ci=GREEN)
    _write_marker(stage, pools=["claude"])
    assert stage.run(75, sha(75))[0] == "done"
    _write_marker(stage, pools=["codex"])
    stage.put_pull(76, sha(76), files=["bin/x"], ci=GREEN)
    state, reason = stage.run(76, sha(76))
    assert state == "queued" and fpr.reviewslots.parse_slot_wait(reason)[0] == {"codex"}


def test_one_contended_handoff_with_a_fake_mopsus(stage, monkeypatch):
    m = stage.mopsus
    _one_slot_per_pool(stage, monkeypatch)
    stage.seats("code_reviewer", [1])                    # one seat: the codex pool
    for pr in (72, 73, 74):
        stage.put_pull(pr, sha(pr), files=["bin/x"], ci=GREEN)

    def contender_asks():
        m._slot_begin_sweep()
        miss = m.reviewslots.acquire({"codex"})
        assert not miss and miss.full == ["codex"]   # the queue holds the slot
        m._note_slot_wanted("a gate probe", {"codex"})
        m._slot_end_sweep()

    stage.during_dispatch = contender_asks
    assert stage.run(72, sha(72))[0] == "done"
    assert _marker(stage).exists()
    stage.during_dispatch = None

    state, reason = stage.run(73, sha(73))
    assert state == "queued" and fpr.reviewslots.parse_slot_wait(reason)[0] == {"codex"}
    assert len(stage.calls) == 1

    m._slot_begin_sweep()
    with m.reviewslots.acquire({"codex"}) as held:    # mopsus's sweep takes the slot...
        assert held.slots == {"codex": 0}
        m._slot_state["started"] = True
        m._slot_state["started_pools"] |= {"codex"}
        m._slot_end_sweep()                           # ...and only then clears the marker
        assert not _marker(stage).exists()
        state, reason = stage.run(74, sha(74))
        assert state == "queued" and fpr.reviewslots.parse_slot_wait(reason)[0] == {"codex"}
    assert len(stage.calls) == 1


# ------------------------------------- 0259's ordinal rule meets the held queue

def test_a_quota_stop_at_ordinal_3_is_held_and_still_listed_for_mopsus(stage, monkeypatch):
    stage.seats("code_reviewer", [1, 3])
    stage.world.forge.add_review(REPO, 80, sha(80), login="revbot")
    stage.put_pull(80, sha(80), files=["bin/x"], ci=GREEN)
    con = stage.world.connect()
    con.execute("CREATE TABLE review_attempt (repo TEXT, pr INTEGER, head_sha TEXT, "
                "model TEXT, outcome TEXT, session_uuid TEXT, started_at TEXT, "
                "stopped_at TEXT, ordinal INTEGER, position TEXT)")
    con.execute("INSERT INTO review_attempt (repo, pr, head_sha, outcome, started_at, "
                "ordinal, position) VALUES (?,?,?,?,?,3,'code_reviewer')",
                (REPO, 80, sha(80), "quota", "2026-12-01T00:00:00Z"))
    con.commit()
    con.close()

    state, reason = stage.run(80, sha(80))
    assert state == "held" and "ordinal 3: outcome=quota" in reason and stage.calls == []

    monkeypatch.setattr(stage.mopsus.fwatch, "_forge", lambda token: stage.world.forge)
    rows = stage.mopsus.held_review_queue("tok", db=str(stage.world.db))
    assert [(r["repo"], r["pr"], r["ordinal"]) for r in rows] == [(REPO, 80, 3)]

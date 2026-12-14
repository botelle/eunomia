"""Tests for plan 0225: every ledger stage carries the time the plan spent
in it, `ci` is a stage of its own, and every stage carries `failures`,
`pr` and `note`.

Reuses `test_plan_ledger_stages.py`'s `Db`/`FakeFleetlib`/`FakeOrch` (the
dispatch-shaped fixtures) and `test_plan_ledger_filings.py`'s `_init_repo`/
`_merge_plan` (real merge commits, needed for `approved.seconds` and
`total_seconds`, which read the landing commit's own committer date) —
the same cross-test-file import pattern the rest of this suite already
uses, rather than a third copy of either fixture.
"""
import datetime
import importlib.machinery
import importlib.util
import json
from pathlib import Path

from test_plan_ledger_stages import Db, FakeFleetlib, FakeOrch, REPO, NOW
from test_plan_ledger_filings import _init_repo, _merge_plan

BIN = Path(__file__).resolve().parent.parent / "bin"
FLEET_PLAN = BIN / "fleet-plan"


def _load(path, name):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


fp = _load(FLEET_PLAN, "fleet_plan_stage_times")


def _ledger(files, db, repo_root, fleetlib=None, orch=None, now=NOW):
    return fp.ledger(files, db=db, repo=REPO, repo_root=repo_root, ref="main",
                     fleetlib_mod=fleetlib or FakeFleetlib(), orch_mod=orch or FakeOrch(),
                     now=now)


def _rows(data):
    return {r["id"]: r for r in data["rows"]}


def _stages(data, pid):
    return _rows(data)[pid]["stages"]


def _iso(dt):
    return dt.isoformat().replace("+00:00", "Z")


# ------------------------------------------------------- key order and meta

def test_stage_key_order_and_meta_keys_on_every_stage(tmp_path):
    repo_root = _init_repo(tmp_path)
    f = _merge_plan(repo_root, "0100-a", pr=50)
    db = Db(tmp_path)
    db.run("0100-a", "merged", pr=50, rounds=1)
    db.review_round(50, 1, "APPROVED", "2026-09-10T10:30:00Z")
    data = _ledger([f], db.commit(), repo_root)
    stages = _stages(data, "0100-a")
    assert list(stages) == list(fp.STAGE_NAMES)
    assert list(fp.STAGE_NAMES) == ["submitted", "approved", "test", "implementation",
                                    "ci", "review", "merged"]
    for name in fp.STAGE_NAMES:
        assert {"failures", "pr", "note"} <= set(stages[name]), name


# ------------------------------------------------- the eunomia 0220 example

def test_eunomia_0220_shaped_dispatch(tmp_path):
    """Section 2's worked example: one dispatch, five implementer sessions
    (four failing, the fifth opening the pull request), five CI waits
    (three of them failed), and two reviewer rounds, neither approving."""
    committer_date = "2026-09-10T09:56:43Z"
    repo_root = _init_repo(tmp_path)
    f = _merge_plan(repo_root, "0220-a", pr=1502, committer_date=committer_date)
    db = Db(tmp_path)
    lease = "branch--feat-0220-a--001"
    seq = [0]

    def ph(ts, phase, **kw):
        seq[0] += 1
        db._phase(lease, seq[0], ts, phase, **kw)

    ph("2026-09-10T10:00:00Z", "start", repo=REPO, plan="0220-a", session="s")

    t = datetime.datetime(2026, 9, 10, 10, 0, 0, tzinfo=datetime.timezone.utc)
    impl_secs = [1000, 800, 700, 500, 298]
    for i, secs in enumerate(impl_secs):
        ph(_iso(t), "implementer-start", cwd=f"/tmp/w{i}")
        end = t + datetime.timedelta(seconds=secs)
        rc = 0 if i == len(impl_secs) - 1 else 1
        ph(_iso(end), "implementer-exit", seconds=secs, rc=rc, timed_out=0)
        t = end + datetime.timedelta(seconds=60)

    ph(_iso(t), "verified", pr=1502)
    t += datetime.timedelta(seconds=60)

    ci_waited = [500, 2000, 3000, 2000, 2160]
    ci_fail = {1, 2, 4}
    for i, waited in enumerate(ci_waited):
        if i in ci_fail:
            ph(_iso(t), "ci-timeout", waited=waited, bound=1800, ceiling=1800, state="pending")
        else:
            ph(_iso(t), "ci-resolved", waited=waited, state="success", checks=4)
        t += datetime.timedelta(seconds=60)

    rd1 = t
    rr1 = rd1 + datetime.timedelta(seconds=653)
    ph(_iso(rd1), "review-dispatch", pr=1502, sha="aaaaaaaa")
    ph(_iso(rr1), "review-round", round=4, sha="aaaaaaaa", verdict="REQUEST_CHANGES",
       blocking=10)
    t = rr1 + datetime.timedelta(seconds=60)
    rd2 = t
    rr2 = rd2 + datetime.timedelta(seconds=734)
    ph(_iso(rd2), "review-dispatch", pr=1502, sha="bbbbbbbb")
    ph(_iso(rr2), "review-round", round=5, sha="bbbbbbbb", verdict="REQUEST_CHANGES",
       blocking=14)

    db.review_round(1502, 4, "REQUEST_CHANGES", _iso(rr1), findings_high=10)
    db.review_round(1502, 5, "REQUEST_CHANGES", _iso(rr2), findings_high=14)

    db.lane_run("0220-a", "sub-opus", "pr-opened", "2026-09-10T09:00:00Z",
               "2026-09-10T09:05:00Z", pr=1501)

    data = _ledger([f], db.commit(), repo_root)
    stages = _stages(data, "0220-a")

    impl = stages["implementation"]
    assert impl["seconds"] == 3298 and impl["attempts"] == 5
    assert impl["note"] == "PR #1502 opened, then 4 fix passes"

    ci = stages["ci"]
    assert ci["seconds"] == 9660 and ci["failures"] == 3
    assert ci["note"] == "failed 3 times"

    review = stages["review"]
    assert review["seconds"] == 1387 and review["failures"] == 2
    assert review["note"] == "round 4: 10 blocking; round 5: 14 blocking"

    assert stages["test"]["pr"] == 1501
    assert stages["approved"]["seconds"] == 197


def test_devicerepo_0019_shaped_merged_dispatch(tmp_path):
    """Section 2's second worked example: `merged.seconds` 10,393 and
    `total_seconds` (landing to merge) 39,911."""
    repo_root = _init_repo(tmp_path)
    f = _merge_plan(repo_root, "0019-a", pr=84, committer_date="2026-01-01T00:00:00Z")
    db = Db(tmp_path)
    lease = "branch--feat-0019-a--001"
    landing = datetime.datetime(2026, 1, 1, 0, 0, 0, tzinfo=datetime.timezone.utc)
    merge = landing + datetime.timedelta(seconds=39911)
    approved_phase = merge - datetime.timedelta(seconds=10393)
    start = landing + datetime.timedelta(seconds=300)

    db._phase(lease, 1, _iso(start), "start", repo=REPO, plan="0019-a", session="s")
    db._phase(lease, 2, _iso(start), "implementer-start", cwd="/tmp/w")
    db._phase(lease, 3, _iso(start + datetime.timedelta(seconds=281)), "implementer-exit",
             seconds=281, rc=0, timed_out=0)
    db._phase(lease, 4, _iso(start + datetime.timedelta(seconds=281)), "verified", pr=84)
    db._phase(lease, 5, _iso(approved_phase), "review-approved", pr=84)
    db._phase(lease, 6, _iso(merge), "steward-end", state="merged")

    data = _ledger([f], db.commit(), repo_root)
    stages = _stages(data, "0019-a")
    row = _rows(data)["0019-a"]
    assert stages["merged"]["seconds"] == 10393
    assert row["total_seconds"] == 39911


# ------------------------- review of #1590: H1, non-zero session superseded

def test_implementation_non_zero_last_session_reads_completed_when_dispatch_reached_merge(
        tmp_path):
    """review of #1590, H1: a fix session that exits non-zero still pushes,
    and `review_loop` goes on to the next round rather than stopping — this
    one reaches a merge. `implementation` must read `completed`, not
    `failed`, and `merged` is itself unaffected."""
    repo_root = _init_repo(tmp_path)
    f = _merge_plan(repo_root, "0500-a", pr=70)
    db = Db(tmp_path)
    lease = "branch--feat-0500-a--001"

    db._phase(lease, 1, "2026-10-01T10:00:00Z", "start", repo=REPO, plan="0500-a", session="s")
    db._phase(lease, 2, "2026-10-01T10:00:00Z", "implementer-start", cwd="/tmp/w1")
    db._phase(lease, 3, "2026-10-01T10:10:00Z", "implementer-exit",
             seconds=600, rc=0, timed_out=0)
    db._phase(lease, 4, "2026-10-01T10:10:00Z", "verified", pr=70)
    db._phase(lease, 5, "2026-10-01T10:11:00Z", "review-dispatch", pr=70, sha="aaaaaaaa")
    db._phase(lease, 6, "2026-10-01T10:20:00Z", "review-round", round=1, sha="aaaaaaaa",
             verdict="REQUEST_CHANGES", blocking=5)
    db._phase(lease, 7, "2026-10-01T10:21:00Z", "implementer-start", cwd="/tmp/w2")
    db._phase(lease, 8, "2026-10-01T10:26:00Z", "implementer-exit",
             seconds=300, rc=1, timed_out=0)
    db._phase(lease, 9, "2026-10-01T10:27:00Z", "review-dispatch", pr=70, sha="bbbbbbbb")
    db._phase(lease, 10, "2026-10-01T10:35:00Z", "review-round", round=2, sha="bbbbbbbb",
             verdict="APPROVED", blocking=0)
    db._phase(lease, 11, "2026-10-01T10:36:00Z", "review-approved", pr=70)
    db._phase(lease, 12, "2026-10-01T11:00:00Z", "steward-end", state="merged")
    db.review_round(70, 1, "REQUEST_CHANGES", "2026-10-01T10:20:00Z", findings_high=5)
    db.review_round(70, 2, "APPROVED", "2026-10-01T10:35:00Z", findings_high=0)

    data = _ledger([f], db.commit(), repo_root)
    impl = _stages(data, "0500-a")["implementation"]
    assert impl["state"] == "completed"
    assert impl["failed_at"] is None and impl["reason"] is None
    assert impl["failures"] == 1
    assert impl["note"] == "PR #70 opened, then 1 fix passes"
    assert _stages(data, "0500-a")["merged"]["state"] == "completed"


def test_implementation_non_zero_last_session_reads_running_while_its_lease_is_live(tmp_path):
    """Same shape, but the dispatch has not reached a verdict yet and its
    lease is still live: `implementation` must read `running`, not `failed`
    — the Boundary this fix exists for (plan 0225 §3)."""
    repo_root = _init_repo(tmp_path)
    f = _merge_plan(repo_root, "0500-b", pr=71)
    db = Db(tmp_path)
    lease = "branch--feat-0500-b--001"

    db._phase(lease, 1, "2026-10-01T10:00:00Z", "start", repo=REPO, plan="0500-b", session="s")
    db._phase(lease, 2, "2026-10-01T10:00:00Z", "implementer-start", cwd="/tmp/w1")
    db._phase(lease, 3, "2026-10-01T10:10:00Z", "implementer-exit",
             seconds=600, rc=0, timed_out=0)
    db._phase(lease, 4, "2026-10-01T10:10:00Z", "verified", pr=71)
    db._phase(lease, 5, "2026-10-01T10:11:00Z", "review-dispatch", pr=71, sha="aaaaaaaa")
    db._phase(lease, 6, "2026-10-01T10:20:00Z", "review-round", round=1, sha="aaaaaaaa",
             verdict="REQUEST_CHANGES", blocking=5)
    db._phase(lease, 7, "2026-10-01T10:21:00Z", "implementer-start", cwd="/tmp/w2")
    db._phase(lease, 8, "2026-10-01T10:26:00Z", "implementer-exit",
             seconds=300, rc=1, timed_out=0)
    db.review_round(71, 1, "REQUEST_CHANGES", "2026-10-01T10:20:00Z", findings_high=5)

    data = _ledger([f], db.commit(), repo_root, fleetlib=FakeFleetlib(live=[lease]))
    impl = _stages(data, "0500-b")["implementation"]
    assert impl["state"] == "running"
    assert impl["failed_at"] is None and impl["reason"] is None


def test_implementation_non_zero_last_session_stays_failed_with_no_pr_and_dead_lease(tmp_path):
    """Nothing rescues this one: no PR was ever opened, the dispatch is not
    merged/closed, and the lease is dead — `implementation` must stay
    `failed`, exactly as it was before this fix."""
    repo_root = _init_repo(tmp_path)
    f = _merge_plan(repo_root, "0500-c", pr=72)
    db = Db(tmp_path)
    lease = "branch--feat-0500-c--001"

    db._phase(lease, 1, "2026-10-01T10:00:00Z", "start", repo=REPO, plan="0500-c", session="s")
    db._phase(lease, 2, "2026-10-01T10:00:00Z", "implementer-start", cwd="/tmp/w1")
    db._phase(lease, 3, "2026-10-01T10:10:00Z", "implementer-exit",
             seconds=600, rc=1, timed_out=0)

    data = _ledger([f], db.commit(), repo_root)
    impl = _stages(data, "0500-c")["implementation"]
    assert impl["state"] == "failed"


# ------------------------------------------------------------------- review

def test_review_note_formats_non_approving_rounds_and_approval(tmp_path):
    rounds = [
        {"round": 1, "verdict": "REQUEST_CHANGES", "findings_high": 6},
        {"round": 2, "verdict": "COMMENT", "findings_high": 2},
        {"round": 3, "verdict": "APPROVED", "findings_high": 0},
    ]
    assert fp._review_note(rounds) == \
        "round 1: 6 blocking; round 2: 2 blocking; approved in round 3"


def test_review_seconds_null_without_a_review_dispatch_pairing(tmp_path):
    lease = "N1"
    runs = [{"lease": lease}]
    phases = {lease: [_ph("2026-01-01T00:00:00Z", "review-round", round=1,
                          verdict="APPROVED")]}
    assert fp._review_seconds(runs, phases) is None


def test_review_excludes_a_ci_failure_verdict_from_failures_and_note(tmp_path):
    """Boundary: a `ci-failure` round is counted under `ci`, never `review`
    — no reviewer ran, so blaming the reviewers for a red build would be
    wrong. The `review` table never actually carries this verdict (plan
    0225's own data note), but the filter is defensive, not dead: this
    proves it by inserting one anyway."""
    repo_root = _init_repo(tmp_path)
    f = _merge_plan(repo_root, "0400-a", pr=60)
    db = Db(tmp_path)
    db.run("0400-a", None, pr=60)
    db.review_round(60, 1, "ci-failure", "2026-09-10T10:00:00Z", findings_high=99)
    db.review_round(60, 2, "REQUEST_CHANGES", "2026-09-10T10:30:00Z", findings_high=3)
    data = _ledger([f], db.commit(), repo_root)
    review = _stages(data, "0400-a")["review"]
    assert review["failures"] == 1
    assert review["note"] == "round 2: 3 blocking"


def test_review_seconds_a_ci_failure_round_adds_nothing(tmp_path):
    lease = "N2"
    runs = [{"lease": lease}]
    phases = {lease: [
        _ph("2026-01-01T00:00:00Z", "review-dispatch", pr=1),
        _ph("2026-01-01T00:05:00Z", "review-round", round=1, verdict="APPROVED"),
        _ph("2026-01-01T00:05:00Z", "review-round", round=2, verdict="ci-failure"),
    ]}
    assert fp._review_seconds(runs, phases) == 300


def test_review_seconds_excludes_a_ci_failure_round_that_is_the_next_one(tmp_path):
    """review of #1590: unlike the test above, the `ci-failure` round here
    is the FIRST `review-round` after this `review-dispatch` — the shape
    the exclusion actually has to handle. It must add nothing, and it must
    NOT fall through to the later, unrelated `review-dispatch`/round pair
    that follows on the same lease."""
    lease = "N3"
    runs = [{"lease": lease}]
    phases = {lease: [
        _ph("2026-01-01T00:00:00Z", "review-dispatch", pr=1),
        _ph("2026-01-01T00:20:00Z", "review-round", round=1, verdict="ci-failure"),
        _ph("2026-01-01T00:25:00Z", "review-dispatch", pr=1),
        _ph("2026-01-01T00:30:00Z", "review-round", round=2, verdict="APPROVED"),
    ]}
    assert fp._review_seconds(runs, phases) == 300


# --------------------------------- review of #1590: missing exit, bounded

def test_implementation_missing_exit_does_not_borrow_a_later_sessions_exit(tmp_path):
    """Two sessions on one lease: A's own `implementer-exit` is missing, B's
    is present. A must stay missing its exit (unknown duration, not a
    borrowed success) — not read as a second, phantom-successful attempt
    built from B's 120 seconds."""
    lease = "M5"
    runs = [{"lease": lease, "outcome": None, "failure_reason": None}]
    phases = {lease: [
        _ph("2026-11-10T11:00:00Z", "implementer-start", cwd="/tmp/wa"),
        _ph("2026-11-10T11:05:00Z", "implementer-start", cwd="/tmp/wb"),
        _ph("2026-11-10T11:07:00Z", "implementer-exit", seconds=120, rc=0, timed_out=0),
    ]}
    attempts = fp._implementation_session_attempts(runs, phases, FakeFleetlib(dead=[lease]))
    assert len(attempts) == 2
    a, b = attempts
    assert a["ok"] is False and a["seconds"] is None
    assert a["reason"] == "the session ended without an exit record"
    assert b["ok"] is True and b["seconds"] == 120
    stage = fp._combine_stage("implementation", attempts, None, NOW)
    assert stage["seconds"] is None


# ----------------------------------------------------------------------- ci

def _ph(ts, phase, pr=None, rc=None, timed_out=None, seconds=None, **detail):
    return {"ts": ts, "phase": phase, "pr": pr, "rc": rc, "timed_out": timed_out,
           "seconds": seconds, "detail_json": json.dumps(detail)}


def test_ci_running_wait_reads_running_with_bound_as_budget(tmp_path):
    lease = "L1"
    runs = [{"lease": lease}]
    phases = {lease: [
        _ph("2026-11-10T11:00:00Z", "ci-bound", bound=1800, source="history"),
        _ph("2026-11-10T11:01:00Z", "ci-waiting", state="pending"),
    ]}
    attempts, budget, unknown = fp._ci_attempts(runs, phases, FakeFleetlib(live=[lease]), NOW)
    assert unknown is None
    stage = fp._combine_stage("ci", attempts, budget, NOW)
    assert stage["state"] == "running" and stage["budget_seconds"] == 1800


def test_ci_unresolved_after_failure_with_live_lease_is_running_with_no_over_budget(tmp_path):
    lease = "L2"
    runs = [{"lease": lease}]
    phases = {lease: [_ph("2026-11-10T11:00:00Z", "ci-timeout", waited=1800, bound=1800,
                          ceiling=1800, state="pending")]}
    attempts, budget, unknown = fp._ci_attempts(runs, phases, FakeFleetlib(live=[lease]), NOW)
    stage = fp._combine_stage("ci", attempts, budget, NOW)
    assert stage["state"] == "running"
    assert stage["over_budget"] is None


def test_ci_unresolved_after_failure_with_dead_lease_is_failed(tmp_path):
    lease = "L3"
    runs = [{"lease": lease}]
    phases = {lease: [_ph("2026-11-10T11:00:00Z", "ci-timeout", waited=1800, bound=1800,
                          ceiling=1800, state="pending")]}
    attempts, budget, unknown = fp._ci_attempts(runs, phases, FakeFleetlib(dead=[lease]), NOW)
    stage = fp._combine_stage("ci", attempts, budget, NOW)
    assert stage["state"] == "failed"


def test_ci_timeout_with_no_live_lease_reads_failed(tmp_path):
    lease = "L4"
    runs = [{"lease": lease}]
    phases = {lease: [_ph("2026-11-10T11:00:00Z", "ci-timeout", waited=600)]}
    attempts, budget, unknown = fp._ci_attempts(runs, phases, FakeFleetlib(), NOW)
    stage = fp._combine_stage("ci", attempts, budget, NOW)
    assert stage["state"] == "failed"
    assert stage["reason"] == "CI did not finish within its bound"


def test_ci_none_only_reads_empty(tmp_path):
    lease = "L5"
    runs = [{"lease": lease}]
    phases = {lease: [_ph("2026-11-10T11:00:00Z", "ci-none", polls=2)]}
    attempts, budget, unknown = fp._ci_attempts(runs, phases, FakeFleetlib(), NOW)
    assert unknown is None
    stage = fp._combine_stage("ci", attempts, budget, NOW)
    assert stage["state"] == "empty"


def test_ci_dispatch_with_no_phase_entries_reads_unknown(tmp_path):
    lease = "L6"
    runs = [{"lease": lease}]
    _, _, unknown = fp._ci_attempts(runs, {}, FakeFleetlib(), NOW)
    assert unknown == "no phase log for this plan's dispatches"


def test_ci_one_dispatch_with_no_phases_reads_unknown_even_with_a_newer_dispatch(tmp_path):
    """review of #1590: a plan whose OLDER dispatch logged no phases at all
    (the pre-phase-log shape) and whose NEWER dispatch has a full, resolved
    CI history must still read `unknown` — not `completed` built from only
    the newer dispatch's own 180 seconds, silently dropping the older
    dispatch's untracked CI runs."""
    old_lease, new_lease = "L7a", "L7b"
    runs = [{"lease": old_lease}, {"lease": new_lease}]
    phases = {new_lease: [_ph("2026-11-10T11:00:00Z", "ci-resolved", waited=180,
                              state="success")]}
    attempts, budget, unknown = fp._ci_attempts(runs, phases, FakeFleetlib(), NOW)
    assert unknown == "no phase log for this plan's dispatches"
    assert attempts == [] and budget is None


def test_ci_interrupted_wait_with_dead_lease_reads_failed_not_empty(tmp_path):
    """review of #1590: a `ci-waiting` with no `ci-resolved`/`ci-timeout`
    after it, whose lease has since died, is an abandoned wait — it must
    read `failed`, not disappear as `empty` (as if CI had never run)."""
    lease = "L8"
    runs = [{"lease": lease}]
    phases = {lease: [
        _ph("2026-11-10T11:00:00Z", "ci-bound", bound=1800, source="history"),
        _ph("2026-11-10T11:01:00Z", "ci-waiting", state="pending"),
    ]}
    attempts, budget, unknown = fp._ci_attempts(runs, phases, FakeFleetlib(), NOW)
    assert unknown is None
    stage = fp._combine_stage("ci", attempts, budget, NOW)
    assert stage["state"] == "failed"
    assert stage["seconds"] is None


def test_ci_interrupted_wait_with_dead_lease_does_not_mask_as_earlier_success(tmp_path):
    """Same abandoned wait, but an earlier resolved wait succeeded first —
    the stage must still read `failed` for the newest, abandoned wait, not
    `completed` from the stale earlier success."""
    lease = "L9"
    runs = [{"lease": lease}]
    phases = {lease: [
        _ph("2026-11-10T10:00:00Z", "ci-resolved", waited=120, state="success"),
        _ph("2026-11-10T11:00:00Z", "ci-bound", bound=1800, source="history"),
        _ph("2026-11-10T11:01:00Z", "ci-waiting", state="pending"),
    ]}
    attempts, budget, unknown = fp._ci_attempts(runs, phases, FakeFleetlib(), NOW)
    stage = fp._combine_stage("ci", attempts, budget, NOW)
    assert stage["state"] == "failed"


# --------------------------------------------------------- implementation

def test_implementation_session_without_exit_and_live_lease_is_running(tmp_path):
    lease = "M1"
    runs = [{"lease": lease, "outcome": None, "failure_reason": None}]
    phases = {lease: [_ph("2026-11-10T11:00:00Z", "implementer-start", cwd="/tmp/w")]}
    attempts = fp._implementation_session_attempts(runs, phases, FakeFleetlib(live=[lease]))
    assert attempts[-1]["live"] is True and attempts[-1]["ok"] is None


def test_implementation_session_without_exit_and_dead_lease_is_failed_with_null_seconds(tmp_path):
    lease = "M2"
    runs = [{"lease": lease, "outcome": None, "failure_reason": None}]
    phases = {lease: [_ph("2026-11-10T11:00:00Z", "implementer-start", cwd="/tmp/w")]}
    attempts = fp._implementation_session_attempts(runs, phases, FakeFleetlib(dead=[lease]))
    assert attempts[-1]["live"] is False and attempts[-1]["ok"] is False
    assert attempts[-1]["seconds"] is None


def test_implementation_no_verified_marked_pr_fails_the_last_session_with_that_reason(tmp_path):
    lease = "M3"
    reason = "no verified marked PR: session exited 0 (session exit 0)"
    runs = [{"lease": lease, "outcome": "failed", "failure_reason": reason}]
    phases = {lease: [
        _ph("2026-11-10T11:00:00Z", "implementer-start", cwd="/tmp/w"),
        _ph("2026-11-10T11:02:00Z", "implementer-exit", seconds=120, rc=0, timed_out=0),
    ]}
    attempts = fp._implementation_session_attempts(runs, phases, FakeFleetlib())
    assert attempts[-1]["ok"] is False
    assert attempts[-1]["reason"] == reason


def test_implementation_dispatch_with_no_implementer_start_reads_as_today(tmp_path):
    lease = "M4"
    runs = [{"lease": lease, "pr": None, "outcome": "failed",
            "failure_reason": "dependency install failed",
            "started_ts": "2026-11-10T11:00:00Z", "current_phase_ts": "2026-11-10T11:05:00Z",
            "impl_seconds": None}]
    attempts = fp._implementation_session_attempts(runs, {}, FakeFleetlib())
    assert len(attempts) == 1
    assert attempts[0]["ok"] is False and attempts[0]["reason"] == "dependency install failed"


# --------------------------------------------------------------- row totals

def test_tokens_total_both_one_and_neither(tmp_path):
    rec = lambda i, o: {"input": i, "output": o, "cache_read": 0, "source": "session"}
    none_tok = dict(fp._NO_TOKENS)
    both = {"implementation": {"tokens": rec(100, 50)}, "review": {"tokens": rec(10, 5)}}
    assert fp._tokens_total(both) == 165
    one = {"implementation": {"tokens": rec(100, 50)}, "review": {"tokens": none_tok}}
    assert fp._tokens_total(one) == 150
    neither = {"implementation": {"tokens": none_tok}, "review": {"tokens": none_tok}}
    assert fp._tokens_total(neither) is None


def test_a_never_dispatched_plan_has_null_seconds_everywhere_not_zero(tmp_path):
    repo_root = _init_repo(tmp_path)
    f = _merge_plan(repo_root, "0300-a", pr=90)
    db = Db(tmp_path)
    data = _ledger([f], db.commit(), repo_root)
    stages = _stages(data, "0300-a")
    for name in fp.STAGE_NAMES:
        assert stages[name]["seconds"] is None, name


def test_the_test_stage_budget_is_the_lane_run_bound():
    """Plan 0278 D9: the `lane_run` attempt is bounded by fleet-lane's spawn
    timeout, not by fleet-meet's, so the stage's budget is that constant."""
    lane = _load(BIN / "fleet-lane", "fleet_lane_budget")
    assert fp._TEST_LANE_BUDGET_SECONDS == lane.SPAWN_TIMEOUT_SECONDS

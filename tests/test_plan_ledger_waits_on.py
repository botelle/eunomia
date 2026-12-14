"""Tests for plan 0226: every unfinished plan's ledger row carries
`waits_on` — `null` for `done`/`abandoned`, else `{kind, stage, since,
detail, pr}`.

Reuses `test_plan_ledger_stages.py`'s `Db`/`FakeFleetlib`/`FakeOrch` and
`test_plan_ledger_filings.py`'s `_init_repo`/`_merge_plan` (real merge
commits, needed for `since` on the `draft`/`held` kinds, which read the
landing commit's own committer date) — the same cross-test-file import
pattern the rest of this suite already uses. `Db` here adds `pull_request`/
`pull_sync` (plan 0224's tables) and `dependency_hold`/`plan_blocked`
(plan 0226's own two new sources), rather than a third copy of any of
them.
"""
import datetime
import importlib.machinery
import importlib.util
import json
import re
from pathlib import Path

import pytest

from test_plan_ledger_stages import Db as _StagesDb, FakeFleetlib, FakeOrch, REPO, NOW
from test_plan_ledger_filings import _init_repo, _merge_plan

BIN = Path(__file__).resolve().parent.parent / "bin"
FLEET_PLAN = BIN / "fleet-plan"
FLEET_WATCH = BIN / "fleet-watch"
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "plan-ledger" / "rows-v2.json"


def _load(path, name):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


fp = _load(FLEET_PLAN, "fleet_plan_waits_on")


class Db(_StagesDb):
    """`test_plan_ledger_stages.Db`, plus plan 0224's `pull_request`/
    `pull_request_sync` rows and plan 0226's `dependency_hold`/
    `plan-blocked` sources — the three new reads D8's own section needs,
    layered onto the one `Db` the rest of this suite already shares."""

    def __init__(self, tmp_path, name="fleet.db"):
        super().__init__(tmp_path, name)
        self.con.execute("""CREATE TABLE dependency_hold (
            repo TEXT, plan TEXT, dep TEXT, form TEXT, reason TEXT, detail TEXT,
            created_at REAL, updated_at REAL)""")

    def pull_request(self, repo, number, state="merged", opened_at=None, closed_at=None,
                     merged_at=None, author="implbot", plan_marker=None, intakebot_marker=0,
                     filed_by_user=None, filed_by_name=None, forge_updated_at=None):
        now = 0.0
        self.con.execute(
            "INSERT INTO pull_request (repo, number, state, opened_at, closed_at, "
            "merged_at, author, plan_marker, intakebot_marker, filed_by_user, filed_by_name, "
            "forge_updated_at, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (repo.lower(), number, state, opened_at, closed_at, merged_at, author,
             plan_marker, intakebot_marker, filed_by_user, filed_by_name,
             forge_updated_at or merged_at or opened_at, now, now))
        return self

    def pull_sync(self, succeeded_at=None, complete_through=None, error=None):
        self.con.execute(
            "INSERT INTO pull_request_sync (id, attempted_at, succeeded_at, error, "
            "complete_through, backfill_page, walk_started_at, repos_digest, "
            "window_since, window_page, created_at, updated_at) VALUES "
            "(1, ?, ?, ?, ?, NULL, NULL, 'x', NULL, NULL, 0.0, 0.0)",
            (succeeded_at or complete_through, succeeded_at, error, complete_through))
        return self

    def dependency_hold(self, plan, dep, detail, form="unmet", reason="unmet", repo=REPO):
        self.con.execute(
            "INSERT INTO dependency_hold (repo, plan, dep, form, reason, detail, "
            "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
            (repo, plan, dep, form, reason, detail, 0.0, 0.0))
        return self

    def plan_blocked(self, plan, dependency, form, reason, detail, ts, repo=REPO, pr=None):
        payload = {"plan": plan, "dependency": dependency, "form": form,
                  "reason": reason, "detail": detail}
        if pr is not None:
            payload["pr"] = pr
        self._line += 1
        self.con.execute(
            "INSERT INTO event VALUES (?,?,?,?,?,?,?,?,?,?)",
            (ts, "watch", "plan-blocked", repo, pr, None, None, json.dumps(payload),
             "events.jsonl", self._line))
        return self


def _ledger(files, db, repo_root, fleetlib=None, orch=None, now=NOW):
    return fp.ledger(files, db=db, repo=REPO, repo_root=repo_root, ref="main",
                     fleetlib_mod=fleetlib or FakeFleetlib(), orch_mod=orch or FakeOrch(),
                     now=now)


def _rows(data):
    return {r["id"]: r for r in data["rows"]}


def _waits(data, pid):
    return _rows(data)[pid]["waits_on"]


# -------------------------------------------------------------------- D1

def test_waits_on_is_null_exactly_for_done_and_abandoned(tmp_path):
    repo_root = _init_repo(tmp_path)
    f_done = _merge_plan(repo_root, "0600-a", status="done", pr=1)
    f_abandoned = _merge_plan(repo_root, "0600-b", status="abandoned", pr=2,
                              branch="feat/0600-b")
    f_ready = _merge_plan(repo_root, "0600-c", status="ready", pr=3, branch="feat/0600-c")
    f_draft = _merge_plan(repo_root, "0600-d", status="draft", pr=4, branch="feat/0600-d")
    db = Db(tmp_path).commit()
    data = _ledger([f_done, f_abandoned, f_ready, f_draft], db, repo_root)
    assert _waits(data, "0600-a") is None
    assert _waits(data, "0600-b") is None
    assert _waits(data, "0600-c") is not None
    assert _waits(data, "0600-d") is not None


def test_removing_the_status_rule_would_wrongly_null_a_draft_with_a_merged_pr(tmp_path):
    """D1's status rule: the ONLY statuses that give `null` are `done` and
    `abandoned`. A `draft` plan whose own pull request merged is still
    `not_closed`, never `null` — a reader that read "has a pull request" as
    "finished" would get this one wrong."""
    repo_root = _init_repo(tmp_path)
    f = _merge_plan(repo_root, "0601-a", status="draft", pr=601)
    db = (Db(tmp_path)
         .pull_request(REPO, 601, state="merged", opened_at="2026-01-01T00:00:00Z",
                       merged_at="2026-01-01T01:00:00Z", plan_marker="0601-a")
         .pull_sync(succeeded_at="2026-01-02T00:00:00Z", complete_through="2026-01-02T00:00:00Z"))
    data = _ledger([f], db.commit(), repo_root)
    waits = _waits(data, "0601-a")
    assert waits is not None
    assert waits["kind"] == "not_closed"


# -------------------------------------------------------------- rule order

def test_merge_wins_over_running_with_a_live_steward_lease(tmp_path):
    """D3 order: an approved pull request with a LIVE steward lease is
    `merge`, not `running` — rule 1 is checked before rule 2."""
    repo_root = _init_repo(tmp_path)
    f = _merge_plan(repo_root, "0602-a", pr=602)
    db = Db(tmp_path)
    lease = "branch--feat-0602-a--001"
    db._phase(lease, 1, "2026-02-01T10:00:00Z", "start", repo=REPO, plan="0602-a", session="s")
    db._phase(lease, 2, "2026-02-01T10:10:00Z", "review-round", round=1)
    db._phase(lease, 3, "2026-02-01T10:11:00Z", "review-approved", pr=602)
    db._phase(lease, 4, "2026-02-01T10:12:00Z", "verified", pr=602)
    db = (db.pull_request(REPO, 602, state="open", opened_at="2026-02-01T10:12:30Z",
                          plan_marker="0602-a")
         .pull_sync(succeeded_at="2026-02-01T10:13:00Z",
                    complete_through="2026-02-01T10:13:00Z"))
    data = _ledger([f], db.commit(), repo_root, fleetlib=FakeFleetlib(live=[lease]))
    waits = _waits(data, "0602-a")
    assert waits["kind"] == "merge"
    assert waits["stage"] == "merged"
    assert waits["since"] == "2026-02-01T10:11:00Z"
    assert waits["detail"] == "PR #602 is approved and waits for your merge."
    assert waits["pr"] == 602


def test_question_wins_over_failed_on_a_dead_lease(tmp_path):
    """D3 order: an unanswered question on a DEAD lease is `question`, not
    `failed` — rule 3 is checked before rule 7."""
    repo_root = _init_repo(tmp_path)
    f = _merge_plan(repo_root, "0603-a", pr=603)
    db = Db(tmp_path)
    lease = "branch--feat-0603-a--001"
    db._phase(lease, 1, "2026-02-02T10:00:00Z", "start", repo=REPO, plan="0603-a", session="s")
    db._phase(lease, 2, "2026-02-02T10:05:00Z", "plan-question", question_id="q1",
             where=json.dumps({"issue": 213}))
    data = _ledger([f], db.commit(), repo_root, fleetlib=FakeFleetlib(dead=[lease]))
    waits = _waits(data, "0603-a")
    assert waits["kind"] == "question"
    assert waits["stage"] == "implementation"
    assert waits["since"] == "2026-02-02T10:05:00Z"
    assert waits["detail"] == ("The implementer asked a question and no answer is "
                               "recorded. It is on issue #213.")


def test_not_closed_wins_over_draft(tmp_path):
    """D3 order: a merged pull request under a `draft` plan reads
    `not_closed`, not `draft` — rule 4 is checked before rule 5."""
    repo_root = _init_repo(tmp_path)
    f = _merge_plan(repo_root, "0604-a", status="draft", pr=604)
    db = Db(tmp_path).run("0604-a", "merged", pr=604)
    data = _ledger([f], db.commit(), repo_root)
    waits = _waits(data, "0604-a")
    assert waits["kind"] == "not_closed"
    assert "still says draft" in waits["detail"]


def test_an_older_merged_pr_with_a_newer_open_one_follows_the_dispatcher_never_not_closed(
        tmp_path):
    """D2/Boundary: the settled pull request is the NEWEST non-open one, and
    an OPEN pull request (even a newer, unrelated redispatch) blocks
    `not_closed`/`failed` from firing at all — the plan follows its live
    dispatch instead, the same answer `fleet-watch` would give: it is in
    flight again, not stuck on a stale merge."""
    repo_root = _init_repo(tmp_path)
    f = _merge_plan(repo_root, "0605-a", pr=606)
    lease = "branch--feat-0605-a--002"
    db = (Db(tmp_path)
         .pull_request(REPO, 605, state="merged", opened_at="2026-02-03T00:00:00Z",
                       merged_at="2026-02-03T01:00:00Z", plan_marker="0605-a")
         .pull_request(REPO, 606, state="open", opened_at="2026-02-04T00:00:00Z",
                       plan_marker="0605-a")
         .pull_sync(succeeded_at="2026-02-05T00:00:00Z", complete_through="2026-02-05T00:00:00Z"))
    db.run("0605-a", None, pr=606, lease=lease)
    data = _ledger([f], db.commit(), repo_root, fleetlib=FakeFleetlib(live=[lease]))
    waits = _waits(data, "0605-a")
    assert waits["kind"] not in ("not_closed", "failed")
    assert waits["kind"] == "running"


# ------------------------------------------------------------- D5 fixtures

def _case_approved_unmerged(tmp_path):
    """intakeapp 0009-shaped: a review round approved, the dispatch's lease
    is dead (retired after the merge comment), the pull request is still
    open in the index -> `merge`."""
    repo_root = _init_repo(tmp_path)
    f = _merge_plan(repo_root, "0700-approved-unmerged", pr=700,
                    committer_date="2026-03-01T00:00:00Z")
    db = Db(tmp_path)
    lease = "branch--feat-0700-approved-unmerged--001"
    db._phase(lease, 1, "2026-03-01T01:00:00Z", "start", repo=REPO,
             plan="0700-approved-unmerged", session="s")
    db._phase(lease, 2, "2026-03-01T01:10:00Z", "verified", pr=700)
    db._phase(lease, 3, "2026-03-01T01:11:00Z", "review-dispatch", pr=700, sha="a" * 8)
    db._phase(lease, 4, "2026-03-01T01:20:00Z", "review-round", round=1, verdict="APPROVED")
    db._phase(lease, 5, "2026-03-01T01:21:00Z", "review-approved", pr=700)
    db.review_round(700, 1, "APPROVED", "2026-03-01T01:20:00Z")
    db = db.pull_request(REPO, 700, state="open", opened_at="2026-03-01T01:09:00Z",
                         plan_marker="0700-approved-unmerged").pull_sync(
                             succeeded_at="2026-03-01T02:00:00Z",
                             complete_through="2026-03-01T02:00:00Z")
    return f, db, repo_root, FakeFleetlib(dead=[lease])


def _case_live_implementer(tmp_path):
    repo_root = _init_repo(tmp_path)
    f = _merge_plan(repo_root, "0701-live-impl", pr=701,
                    committer_date="2026-03-02T00:00:00Z")
    db = Db(tmp_path)
    lease = "branch--feat-0701-live-impl--001"
    db._phase(lease, 1, "2026-03-02T01:00:00Z", "start", repo=REPO, plan="0701-live-impl",
             session="s")
    db._phase(lease, 2, "2026-03-02T01:05:00Z", "implementer-start", cwd="/tmp/w1")
    return f, db, repo_root, FakeFleetlib(live=[lease])


def _case_live_ci(tmp_path):
    repo_root = _init_repo(tmp_path)
    f = _merge_plan(repo_root, "0702-live-ci", pr=702,
                    committer_date="2026-03-03T00:00:00Z")
    db = Db(tmp_path)
    lease = "branch--feat-0702-live-ci--001"
    db._phase(lease, 1, "2026-03-03T01:00:00Z", "start", repo=REPO, plan="0702-live-ci",
             session="s")
    db._phase(lease, 2, "2026-03-03T01:05:00Z", "implementer-start", cwd="/tmp/w1")
    db._phase(lease, 3, "2026-03-03T01:10:00Z", "implementer-exit", seconds=300, rc=0,
             timed_out=0)
    db._phase(lease, 4, "2026-03-03T01:11:00Z", "verified", pr=702)
    db._phase(lease, 5, "2026-03-03T01:12:00Z", "ci-bound", bound=1800, source="history")
    db._phase(lease, 6, "2026-03-03T01:13:00Z", "ci-waiting", state="pending")
    return f, db, repo_root, FakeFleetlib(live=[lease])


def _case_question(tmp_path):
    repo_root = _init_repo(tmp_path)
    f = _merge_plan(repo_root, "0703-question", pr=703,
                    committer_date="2026-03-04T00:00:00Z")
    db = Db(tmp_path)
    lease = "branch--feat-0703-question--001"
    db._phase(lease, 1, "2026-03-04T01:00:00Z", "start", repo=REPO, plan="0703-question",
             session="s")
    db._phase(lease, 2, "2026-03-04T01:05:00Z", "plan-question", question_id="q1",
             where=json.dumps({"issue": 213}))
    return f, db, repo_root, FakeFleetlib(dead=[lease])


def _case_not_closed_file_still_ready(tmp_path):
    repo_root = _init_repo(tmp_path)
    f = _merge_plan(repo_root, "0704-not-closed-ready", status="ready", pr=704,
                    committer_date="2026-03-05T00:00:00Z")
    db = Db(tmp_path).run("0704-not-closed-ready", "merged", pr=704)
    return f, db, repo_root, FakeFleetlib()


def _case_not_closed_outside_dispatch(tmp_path):
    """infra 0010-shaped: a failed dispatch, merged by hand — the index
    carries the merge, the dispatch record does not."""
    repo_root = _init_repo(tmp_path)
    f = _merge_plan(repo_root, "0705-not-closed-outside", status="ready", pr=705,
                    committer_date="2026-03-06T00:00:00Z")
    db = Db(tmp_path).run("0705-not-closed-outside", "failed",
                         reason="no verified marked PR: session exited 0")
    db = db.pull_request(REPO, 705, state="merged", opened_at="2026-03-06T01:00:00Z",
                         merged_at="2026-03-06T02:00:00Z", plan_marker="0705-not-closed-outside"
                         ).pull_sync(succeeded_at="2026-03-06T03:00:00Z",
                                    complete_through="2026-03-06T03:00:00Z")
    return f, db, repo_root, FakeFleetlib()


def _case_not_closed_draft(tmp_path):
    repo_root = _init_repo(tmp_path)
    f = _merge_plan(repo_root, "0706-not-closed-draft", status="draft", pr=706,
                    committer_date="2026-03-07T00:00:00Z")
    db = Db(tmp_path).run("0706-not-closed-draft", "merged", pr=706)
    return f, db, repo_root, FakeFleetlib()


def _case_draft_no_pr(tmp_path):
    repo_root = _init_repo(tmp_path)
    f = _merge_plan(repo_root, "0707-draft-no-pr", status="draft", pr=707,
                    committer_date="2026-03-08T00:00:00Z")
    db = Db(tmp_path)
    return f, db, repo_root, FakeFleetlib()


def _case_merged_then_closed(tmp_path):
    """usagebar 0001-shaped: #16 merged, then a redispatch's #29 closed
    without merge — the newer, settled pull request wins."""
    repo_root = _init_repo(tmp_path)
    f = _merge_plan(repo_root, "0708-merged-then-closed", status="ready", pr=16,
                    committer_date="2026-03-09T00:00:00Z")
    db = Db(tmp_path)
    db = db.pull_request(REPO, 16, state="merged", opened_at="2026-03-09T01:00:00Z",
                         merged_at="2026-03-09T02:00:00Z",
                         plan_marker="0708-merged-then-closed")
    db = db.pull_request(REPO, 29, state="closed", opened_at="2026-03-10T00:00:00Z",
                         closed_at="2026-03-10T01:00:00Z",
                         plan_marker="0708-merged-then-closed")
    db = db.pull_sync(succeeded_at="2026-03-10T02:00:00Z",
                      complete_through="2026-03-10T02:00:00Z")
    return f, db, repo_root, FakeFleetlib()


def _case_review_bound_exhausted(tmp_path):
    """eunomia 0220-shaped: the review bound ran out without an approval."""
    repo_root = _init_repo(tmp_path)
    f = _merge_plan(repo_root, "0709-review-bound", pr=709,
                    committer_date="2026-03-11T00:00:00Z")
    db = Db(tmp_path)
    lease = "branch--feat-0709-review-bound--001"
    db._phase(lease, 1, "2026-03-11T01:00:00Z", "start", repo=REPO, plan="0709-review-bound",
             session="s")
    db._phase(lease, 2, "2026-03-11T01:05:00Z", "verified", pr=709)
    db._phase(lease, 3, "2026-03-11T01:10:00Z", "review-round", round=4,
             verdict="REQUEST_CHANGES")
    db._phase(lease, 4, "2026-03-11T01:20:00Z", "review-stopped",
             detail="review bound 5 exhausted for operator/eunomia without an approval",
             rounds=5)
    db.review_round(709, 4, "REQUEST_CHANGES", "2026-03-11T01:10:00Z", findings_high=10)
    db._event("2026-03-11T01:21:00Z", "plan-failed", lease, REPO,
             reason="review bound 5 exhausted for operator/eunomia without an approval")
    return f, db, repo_root, FakeFleetlib()


def _case_no_verified_marked_pr(tmp_path):
    """eunomia 0193-shaped: the session exited 0 but opened no verified
    marked pull request, while an unrelated pull request it never named
    sits open in the index."""
    repo_root = _init_repo(tmp_path)
    f = _merge_plan(repo_root, "0710-no-verified", pr=710,
                    committer_date="2026-03-12T00:00:00Z")
    db = Db(tmp_path).run(
        "0710-no-verified", "failed",
        reason="no verified marked PR: session exited 0 (session exit 0)")
    db = db.pull_request(REPO, 710, state="open", opened_at="2026-03-12T01:00:00Z",
                         plan_marker="0710-no-verified")
    db = db.pull_sync(succeeded_at="2026-03-12T02:00:00Z",
                      complete_through="2026-03-12T02:00:00Z")
    return f, db, repo_root, FakeFleetlib()


def _case_dead_dispatch(tmp_path):
    repo_root = _init_repo(tmp_path)
    f = _merge_plan(repo_root, "0711-dead-dispatch", pr=711,
                    committer_date="2026-03-13T00:00:00Z")
    db = Db(tmp_path)
    lease = "branch--feat-0711-dead-dispatch--001"
    db._phase(lease, 1, "2026-03-13T01:00:00Z", "start", repo=REPO, plan="0711-dead-dispatch",
             session="s")
    db._phase(lease, 2, "2026-03-13T01:05:00Z", "implementer-start", cwd="/tmp/w1")
    return f, db, repo_root, FakeFleetlib(dead=[lease])


def _case_dependency_hold(tmp_path):
    repo_root = _init_repo(tmp_path)
    f = _merge_plan(repo_root, "0712-dep-hold", pr=712,
                    committer_date="2026-03-14T00:00:00Z")
    db = Db(tmp_path).dependency_hold(
        "0712-dep-hold", "plan:0050-some-other-plan",
        "0050-some-other-plan is status='ready', not done")
    return f, db, repo_root, FakeFleetlib()


def _case_overlap_hold(tmp_path):
    repo_root = _init_repo(tmp_path)
    f = _merge_plan(repo_root, "0713-overlap-hold", pr=713,
                    committer_date="2026-03-15T00:00:00Z")
    db = Db(tmp_path).plan_blocked(
        "0713-overlap-hold", "overlap:0099-other", "overlap", "overlap",
        "0099-other (PR #88) is in flight and shares 'bin/x' — waits for it to merge or close",
        "2026-03-15T01:00:00Z", pr=88)
    return f, db, repo_root, FakeFleetlib()


def _case_nothing_recorded(tmp_path):
    repo_root = _init_repo(tmp_path)
    f = _merge_plan(repo_root, "0714-nothing-recorded", pr=714,
                    committer_date="2026-03-16T00:00:00Z")
    db = Db(tmp_path)
    return f, db, repo_root, FakeFleetlib()


_CASES = {
    "approved, unmerged": _case_approved_unmerged,
    "a live implementer session": _case_live_implementer,
    "a live CI wait": _case_live_ci,
    "an unanswered question": _case_question,
    "merged, file still ready": _case_not_closed_file_still_ready,
    "merged outside the dispatch record": _case_not_closed_outside_dispatch,
    "merged, file still draft": _case_not_closed_draft,
    "a draft with no pull request": _case_draft_no_pr,
    "merged, then a later one closed": _case_merged_then_closed,
    "review bound used up": _case_review_bound_exhausted,
    "no verified marked PR": _case_no_verified_marked_pr,
    "a dispatch that died": _case_dead_dispatch,
    "a dependency hold": _case_dependency_hold,
    "an overlap hold": _case_overlap_hold,
    "nothing recorded": _case_nothing_recorded,
}

_EXPECTED_KIND = {
    "approved, unmerged": "merge",
    "a live implementer session": "running",
    "a live CI wait": "running",
    "an unanswered question": "question",
    "merged, file still ready": "not_closed",
    "merged outside the dispatch record": "not_closed",
    "merged, file still draft": "not_closed",
    "a draft with no pull request": "draft",
    "merged, then a later one closed": "failed",
    "review bound used up": "failed",
    "no verified marked PR": "failed",
    "a dispatch that died": "failed",
    "a dependency hold": "held",
    "an overlap hold": "held",
    "nothing recorded": "held",
}


@pytest.mark.parametrize("name", sorted(_CASES))
def test_d5_case_kind(tmp_path, name):
    f, db, repo_root, fleetlib = _CASES[name](tmp_path)
    data = _ledger([f], db.commit(), repo_root, fleetlib=fleetlib)
    pid = f.stem
    waits = _waits(data, pid)
    assert waits is not None, name
    assert waits["kind"] == _EXPECTED_KIND[name], name


# --------------------------------------- DoD: remove one design point at a time

def test_removing_the_liveness_check_would_misread_a_dead_lease_as_running(tmp_path):
    """DoD: the liveness check matters because a dispatch with no terminal
    record is `running` ONLY while its OWN heartbeat verdict says so — the
    same shape (no `implementer-exit`, no outcome) reads `running` on a
    live lease and `failed` on a dead one. A rule that read "no terminal
    record" alone, without the heartbeat, would answer both the same way."""
    repo_root = _init_repo(tmp_path)
    f_live = _merge_plan(repo_root, "0725-live", pr=725)
    f_dead = _merge_plan(repo_root, "0726-dead", pr=726, branch="feat/0726-dead")
    lease_live = "branch--feat-0725-live--001"
    lease_dead = "branch--feat-0726-dead--001"
    db = Db(tmp_path)
    db._phase(lease_live, 1, "2026-04-01T10:00:00Z", "start", repo=REPO, plan="0725-live",
             session="s")
    db._phase(lease_dead, 1, "2026-04-02T10:00:00Z", "start", repo=REPO, plan="0726-dead",
             session="s")
    data = _ledger([f_live, f_dead], db.commit(), repo_root,
                   fleetlib=FakeFleetlib(live=[lease_live], dead=[lease_dead]))
    assert _waits(data, "0725-live")["kind"] == "running"
    assert _waits(data, "0726-dead")["kind"] == "failed"


def test_removing_the_newest_settled_rule_would_misread_usagebar_0001_as_not_closed(tmp_path):
    """DoD: the settled pull request must be the NEWEST non-open one — the
    oldest-first alternative would pick the merged #16 here and read
    `not_closed`, hiding that the real, later #29 was closed unmerged and
    needs a fresh redispatch comment."""
    f, db, repo_root, fleetlib = _case_merged_then_closed(tmp_path)
    data = _ledger([f], db.commit(), repo_root, fleetlib=fleetlib)
    waits = _waits(data, f.stem)
    assert waits["kind"] == "failed"
    assert waits["pr"] == 29


def test_d5_fixture_matches_the_committed_rows(tmp_path):
    """Every case's `waits_on`, frozen in `rows-v2.json` — a change to the
    shape or the classification is a change to that file in the same pull
    request (D5)."""
    expected = json.loads(FIXTURE.read_text())
    for i, (name, builder) in enumerate(_CASES.items()):
        sub = tmp_path / f"case-{i}"
        sub.mkdir()
        f, db, repo_root, fleetlib = builder(sub)
        data = _ledger([f], db.commit(), repo_root, fleetlib=fleetlib)
        pid = f.stem
        waits = _waits(data, pid)
        assert waits == expected[name], name


def test_review_bound_exhausted_detail_names_round_and_bound(tmp_path):
    f, db, repo_root, fleetlib = _case_review_bound_exhausted(tmp_path)
    data = _ledger([f], db.commit(), repo_root, fleetlib=fleetlib)
    waits = _waits(data, "0709-review-bound")
    assert waits["detail"].startswith("Round 4 of 5 ended with 10 blocking findings.")
    assert waits["stage"] == "review"


def test_a_dependency_hold_detail_names_the_dependency(tmp_path):
    f, db, repo_root, fleetlib = _case_dependency_hold(tmp_path)
    data = _ledger([f], db.commit(), repo_root, fleetlib=fleetlib)
    waits = _waits(data, "0712-dep-hold")
    assert waits["detail"].startswith("Waits on plan:0050-some-other-plan: ")
    assert waits["stage"] == "approved"


def test_multiple_dependency_holds_name_the_first_and_count_the_rest(tmp_path):
    repo_root = _init_repo(tmp_path)
    f = _merge_plan(repo_root, "0715-dep-holds", pr=715)
    db = (Db(tmp_path)
         .dependency_hold("0715-dep-holds", "plan:0050-a", "0050-a not done")
         .dependency_hold("0715-dep-holds", "plan:0060-b", "0060-b not done"))
    data = _ledger([f], db.commit(), repo_root)
    waits = _waits(data, "0715-dep-holds")
    assert waits["kind"] == "held"
    assert "(and 1 more)" in waits["detail"]


def test_an_overlap_hold_detail_comes_from_the_event_not_dependency_hold(tmp_path):
    f, db, repo_root, fleetlib = _case_overlap_hold(tmp_path)
    data = _ledger([f], db.commit(), repo_root, fleetlib=fleetlib)
    waits = _waits(data, "0713-overlap-hold")
    assert waits["detail"].startswith("Last recorded hold: ")
    assert "0099-other" in waits["detail"]


def test_a_partial_built_event_points_at_the_pr_and_quotes_nothing(tmp_path):
    repo_root = _init_repo(tmp_path)
    f = _merge_plan(repo_root, "0716-partial", status="ready", pr=716,
                    committer_date="2026-03-17T00:00:00Z")
    db = Db(tmp_path).run("0716-partial", "merged", pr=716)
    db = db.plan_blocked("0716-partial", "pr:#716", "built", "partial",
                         "the migration script still needs a dry-run flag",
                         "2026-03-17T01:00:00Z", pr=716)
    data = _ledger([f], db.commit(), repo_root)
    waits = _waits(data, "0716-partial")
    assert waits["kind"] == "not_closed"
    assert "PR #716 records that part of the plan was left undone." in waits["detail"]
    assert "migration script" not in waits["detail"]
    assert "Left to do" not in waits["detail"]
    assert "no Remainder: line" not in waits["detail"]


def test_the_no_remainder_placeholder_never_reaches_detail(tmp_path):
    repo_root = _init_repo(tmp_path)
    f = _merge_plan(repo_root, "0717-placeholder", status="ready", pr=717,
                    committer_date="2026-03-17T00:00:00Z")
    db = Db(tmp_path).run("0717-placeholder", "merged", pr=717)
    db = db.plan_blocked("0717-placeholder", "pr:#717", "built", "partial",
                         "no Remainder: line", "2026-03-17T01:00:00Z", pr=717)
    data = _ledger([f], db.commit(), repo_root)
    waits = _waits(data, "0717-placeholder")
    assert waits["kind"] == "not_closed"
    assert "Remainder" not in waits["detail"]


# ------------------------------------------------- without a working index

def test_no_index_merged_outcome_reads_not_closed_from_the_dispatch_record(tmp_path):
    repo_root = _init_repo(tmp_path)
    f = _merge_plan(repo_root, "0717-no-index-merged", status="ready", pr=717,
                    committer_date="2026-03-18T00:00:00Z")
    db = Db(tmp_path).run("0717-no-index-merged", "merged", pr=717).commit()
    data = _ledger([f], db, repo_root)
    waits = _waits(data, "0717-no-index-merged")
    assert waits["kind"] == "not_closed"
    assert waits["pr"] == 717


def test_no_index_failed_outcome_with_a_pr_reads_failed_no_merge_or_close_recorded(tmp_path):
    repo_root = _init_repo(tmp_path)
    f = _merge_plan(repo_root, "0718-no-index-failed", status="ready", pr=718,
                    committer_date="2026-03-19T00:00:00Z")
    db = Db(tmp_path).run("0718-no-index-failed", "failed", pr=718,
                         reason="no verified marked PR: session exited 0").commit()
    data = _ledger([f], db, repo_root)
    waits = _waits(data, "0718-no-index-failed")
    assert waits["kind"] == "failed"
    assert waits["detail"].endswith("No merge or close of PR #718 is recorded.")


def test_no_index_closed_outcome_reads_the_closed_without_merge_failed(tmp_path):
    repo_root = _init_repo(tmp_path)
    f = _merge_plan(repo_root, "0719-no-index-closed", status="ready", pr=719,
                    committer_date="2026-03-20T00:00:00Z")
    db = Db(tmp_path).run("0719-no-index-closed", "closed", pr=719).commit()
    data = _ledger([f], db, repo_root)
    waits = _waits(data, "0719-no-index-closed")
    assert waits["kind"] == "failed"
    assert "closed without merging" in waits["detail"]


# ---------------------------------------------------- agreement with fleet-watch

def _stuck_form_of(watch_mod, plan_id, pr):
    return watch_mod._stuck_form(plan_id, pr)


def test_agrees_with_fleet_watch_on_a_merged_pull_request(tmp_path):
    watch = _load(FLEET_WATCH, "fleet_watch_for_waits_on_agreement")
    pr = {"number": 720, "merged": True, "merged_at": "2026-03-21T00:00:00Z", "body": ""}
    _dep, form, _reason, _detail = _stuck_form_of(watch, "0720-a", pr)
    assert form == "built"

    repo_root = _init_repo(tmp_path)
    f = _merge_plan(repo_root, "0720-a", status="ready", pr=720,
                    committer_date="2026-03-21T00:00:00Z")
    db = Db(tmp_path).run("0720-a", "merged", pr=720).commit()
    data = _ledger([f], db, repo_root)
    assert _waits(data, "0720-a")["kind"] == "not_closed"


def test_agrees_with_fleet_watch_on_a_closed_unmerged_pull_request(tmp_path):
    watch = _load(FLEET_WATCH, "fleet_watch_for_waits_on_agreement_2")
    pr = {"number": 721, "merged": False, "closed_at": "2026-03-22T00:00:00Z", "body": ""}
    _dep, form, _reason, _detail = _stuck_form_of(watch, "0721-a", pr)
    assert form == "rejected"

    repo_root = _init_repo(tmp_path)
    f = _merge_plan(repo_root, "0721-a", status="ready", pr=721,
                    committer_date="2026-03-22T00:00:00Z")
    db = Db(tmp_path).run("0721-a", "closed", pr=721).commit()
    data = _ledger([f], db, repo_root)
    assert _waits(data, "0721-a")["kind"] == "failed"


# ------------------------------------------------------------------- misc

def test_since_is_null_not_a_guess_when_the_landing_is_unknown(tmp_path):
    outside = tmp_path / "no-git-here"
    outside.mkdir(parents=True)
    f = outside / "0722-a.md"
    f.write_text(
        "---\nid: 0722-a\nstatus: ready\nrepo: operator/eunomia\nzone: public\n"
        "tier: 2\npaths:\n  - \"bin/x\"\n---\n\n## 1. Goal\n\ng\n")
    db = Db(tmp_path).commit()
    data = fp.ledger([f], db=db, repo=REPO, repo_root=outside, ref="origin/main",
                     fleetlib_mod=FakeFleetlib(), orch_mod=FakeOrch(), now=NOW)
    waits = _waits(data, "0722-a")
    assert waits["kind"] == "held"
    assert waits["since"] is None


_CLOCK_PAIR_RE = re.compile(r"\d\d:\d\d")


def test_question_text_never_reaches_detail_only_the_issue_number(tmp_path):
    """Boundary: a question's own text can quote source, so `_question_wait`
    carries forward only the `issue` number from its `where` JSON, never the
    free-form question text the implementer posted."""
    secret_question = "SECRET-QUESTION-TEXT-should-never-appear"
    repo_root = _init_repo(tmp_path)
    f = _merge_plan(repo_root, "0723-a", pr=723, committer_date="2026-03-23T00:00:00Z")
    db = Db(tmp_path)
    lease = "branch--feat-0723-a--001"
    db._phase(lease, 1, "2026-03-23T01:00:00Z", "start", repo=REPO, plan="0723-a", session="s")
    db._phase(lease, 2, "2026-03-23T01:05:00Z", "plan-question", question_id="q1",
             where=json.dumps({"issue": 1, "text": secret_question}))
    data = _ledger([f], db.commit(), repo_root, fleetlib=FakeFleetlib(dead=[lease]))
    detail = _waits(data, "0723-a")["detail"]
    assert secret_question not in detail
    assert not _CLOCK_PAIR_RE.search(detail), detail


def test_no_detail_carries_a_clock_time_across_every_d5_case(tmp_path):
    for i, (name, builder) in enumerate(_CASES.items()):
        sub = tmp_path / f"case-{i}"
        sub.mkdir()
        f, db, repo_root, fleetlib = builder(sub)
        data = _ledger([f], db.commit(), repo_root, fleetlib=fleetlib)
        detail = _waits(data, f.stem)["detail"]
        assert not _CLOCK_PAIR_RE.search(detail), (name, detail)

"""mopsus resumes an interrupted dispatch that has an open pull request
(ADR-0033): at most twice per head, never by releasing the lease, and only for
a stop whose reason is an interruption.

The fixtures are tests/test_review_path_gate.py's: a real `fleet.db` built by
the real collector from a `plan-failed` event, mopsus's real `sweep`, and a
stub forge. tests/test_stop_scenarios.py rehearses the same stops end to end,
from the real orchestrator's own reason.
"""
import fcntl
import json
import os
import sqlite3

import pytest

from test_mopsus import _mech, _ledger
from test_mopsus_review_retry import _StubForge, _open_pr
from test_review_path_gate import fq, mp, fc, pin, pages, _requests  # noqa: F401

REPO, PLAN_ID, HEAD = "operator/mech", "0009-x", "deadbeef"

FIX_BACKEND = ("round 1: fix session ended on a backend error after work began: "
               "API 500 after 41s — API Error: 500 Internal server error")
FIX_LIMIT = ("round 1: fix session ended on a backend error after work began: "
             "API 429 after 41s — Claude usage limit reached. Your limit will reset at 5pm.")
FIX_DIED = ("round 1: fix session left the head at 970622c9 — nothing was pushed "
            "(session exit 137).")
REVIEW_TRANSPORT = ("round 1: review dispatch failed: ssh: connect to host vaulthost "
                    "port 22: Operation timed out")
REVIEW_OTHER = ("round 2: review dispatch failed: PermissionError: [Errno 13] "
                "Permission denied: '/x/fleet-config'")
HEAD_UNREAD = "round 1: could not re-read #7's head"
PULLS_UNREAD = ("no verified marked PR: could not read operator/mech pull requests "
                "(failed) after 5 attempts over 10 minutes (session exit 0)")
PULL_UNREAD = ("no verified marked PR: could not read operator/mech's pull request on "
               "feat/0009-x (500) after 5 attempts over 10 minutes (session exit 0)")
AUTHOR_TOKEN = ("token_for(role='authoring') via FLEET_AUTHOR_TOKEN_CMD: helper "
                "produced no token")
REVIEW_HELD = "round 1: held: vendor:codex closed until unknown (seat code_reviewer)"
FIX_CREDENTIAL = ("implementer credential rejected: Failed to authenticate: OAuth "
                  "session expired (fix round 1)")

# failed work, and stops this section leaves alone
NO_EDITS = ("round 1: fix session left the head at 970622c9 — nothing was pushed "
            "(session exit 3).")           # a local writer: no edits produced
PLAIN_EXIT = ("round 1: fix session left the head at 970622c9 — nothing was pushed "
              "(session exit 1).")         # names no cause
PUSHED_NOTHING = "round 1: fix session left the head at 970622c9 — nothing was pushed"
PLAN_LEFT_READY = ("no verified marked PR: #7: plans/0009-x.md still says status: "
                   "ready (session exit 0)")
BOUND = "round 3: bound 3 exhausted — still withholding: revbot (1 finding open)"
FIX_TIMEOUT = "round 1: fix session timed out after 90 min"
REVIEW_LIMIT = ("round 1: review dispatch failed: API error 429 "
                "Subscription quota exhausted")


def _stopped(mp, fc, tmp_path, monkeypatch, reason, pr=7, head=HEAD, marked=None,
             orphaned=True):
    """A failed dispatch whose lease is still the plan's dispatch lease. `pr`
    None is a stop from before the wrapper verified the pull request; `marked`
    is then what the forge's marked-PR scan answers."""
    lease, db, conf = _mech(mp, fc, tmp_path, reason=reason)
    if pr is not None:
        con = sqlite3.connect(str(db))
        con.execute("UPDATE dispatch_phase SET pr=? WHERE lease=?", (pr, lease))
        con.commit()
        con.close()
    forge = _StubForge(pulls={(REPO, 7): _open_pr(head=head)})
    monkeypatch.setattr(mp.fwatch, "_forge", lambda token: forge)
    monkeypatch.setattr(mp.fwatch, "marked_pr",
                        lambda repo, plan_id, token, dry_run=False: marked)
    monkeypatch.setattr(mp.fwatch, "dispatch_leases",
                        lambda: {(REPO, PLAN_ID): {"id": lease, "state": "active"}})
    alive = {"orphaned": orphaned}
    monkeypatch.setattr(mp.fwatch.lib, "is_orphaned", lambda r: alive["orphaned"])
    return lease, db, conf, forge, alive


def _entry(mp, lease):
    return mp._load_state()["leases"][lease]


def _resumed(mp, tmp_path, db, lease, cause, attempt=1):
    assert _requests(db) == [(PLAN_ID, lease, 7, HEAD)]
    (ev,) = _ledger(tmp_path, "review-requeued")[attempt - 1:]
    d = ev["detail"]
    assert (d["reason"], d["cause"], d["kind"]) == ("interrupted", cause, "plan")
    assert (d["attempt"], d["limit"], d["lease"]) == (attempt, 2, lease)
    e = _entry(mp, lease)
    assert e["resumed"] is True and e["cause"] == cause and e["requested_at"]
    assert _ledger(tmp_path, "plan-requeued") == [], "the lease is never released"
    assert mp.lib.read_lease(lease)["state"] == "active"


# --- which stops are interruptions ----------------------------------------------


@pytest.mark.parametrize("reason,cause", [
    (FIX_BACKEND, "fix-round-backend-error"),
    (FIX_DIED, "fix-session-killed"),
    (REVIEW_TRANSPORT, "review-did-not-run"),
    (REVIEW_OTHER, "review-did-not-run"),
    (HEAD_UNREAD, "forge-unreadable"),
])
def test_an_interruption_with_an_open_pull_request_is_resumed_and_pages_nobody(
        reason, cause, mp, fc, fq, pin, tmp_path, monkeypatch, pages):
    lease, db, conf, _, _ = _stopped(mp, fc, tmp_path, monkeypatch, reason)
    assert mp.sweep(conf_path=conf, db=db) == (0, 0)
    assert pages == []
    _resumed(mp, tmp_path, db, lease, cause)
    for _ in range(2):                                   # and only once
        assert mp.sweep(conf_path=conf, db=db) == (0, 0)
    assert len(_requests(db)) == 1 and len(_ledger(tmp_path, "review-requeued")) == 1


@pytest.mark.parametrize("reason,cause", [(PULLS_UNREAD, "forge-unreadable"),
                                          (PULL_UNREAD, "forge-unreadable"),
                                          (AUTHOR_TOKEN, "author-token")])
def test_a_stop_from_before_verification_finds_its_pull_request_on_the_forge(
        reason, cause, mp, fc, fq, pin, tmp_path, monkeypatch, pages):
    marked = dict(_open_pr(head=HEAD), number=7)
    lease, db, conf, _, _ = _stopped(mp, fc, tmp_path, monkeypatch, reason, pr=None,
                                     marked=marked)
    assert mp.sweep(conf_path=conf, db=db) == (0, 0)
    _resumed(mp, tmp_path, db, lease, cause)


@pytest.mark.parametrize("reason", [PULLS_UNREAD, AUTHOR_TOKEN])
def test_with_no_marked_pull_request_nothing_here_applies(
        reason, mp, fc, fq, pin, tmp_path, monkeypatch, pages):
    """The page and brief mopsus sent before this section existed."""
    lease, db, conf, _, _ = _stopped(mp, fc, tmp_path, monkeypatch, reason, pr=None,
                                     marked=None)
    assert mp.sweep(conf_path=conf, db=db) == (1, 0)
    assert _requests(db) == [] and _ledger(tmp_path, "review-requeued") == []
    brief = mp._read_brief(_entry(mp, lease)["handle"])
    assert "resume:" not in brief and "resumed:" not in brief


@pytest.mark.parametrize("reason", [PUSHED_NOTHING, NO_EDITS, PLAIN_EXIT, PLAN_LEFT_READY,
                                    BOUND, FIX_TIMEOUT, REVIEW_LIMIT])
def test_failed_work_is_never_resumed(reason, mp, fc, fq, pin, tmp_path, monkeypatch,
                                      pages):
    """A session that ran to the end and pushed nothing, one that exited
    non-zero without a signal (a local writer's "no edits" is exit 3), a plan
    left `ready`, an exhausted review bound and a fix session the fleet itself
    timed out are not interruptions. A review that failed on what reads as a usage limit has
    no gate to wait on, so it is left for the owner too."""
    lease, db, conf, _, _ = _stopped(mp, fc, tmp_path, monkeypatch, reason)
    assert mp.interruption({"class": mp.classify(reason), "failure_reason": reason}) is None
    assert mp.sweep(conf_path=conf, db=db) == (1, 0)
    assert _requests(db) == [] and _ledger(tmp_path, "review-requeued") == []
    assert set(_entry(mp, lease)) == {"handle"}


@pytest.mark.parametrize("cls", ["review-quota", "review-path"])
def test_a_stop_adr_0016_or_0018_already_resumes_is_not_claimed(mp, cls):
    assert mp.interruption({"class": cls, "failure_reason": REVIEW_OTHER}) is None


def test_escalate_mode_pages_and_resumes_nothing(mp, fc, fq, pin, tmp_path, monkeypatch):
    lease, db, conf, _, _ = _stopped(mp, fc, tmp_path, monkeypatch, FIX_DIED)
    conf.write_text("default = escalate\n")
    assert mp.sweep(conf_path=conf, db=db) == (1, 0)
    assert _requests(db) == []


# --- the bounds -----------------------------------------------------------------


def test_two_per_head_then_it_pages_with_the_count(mp, fc, fq, pin, tmp_path,
                                                   monkeypatch, pages):
    lease, db, conf, _, _ = _stopped(mp, fc, tmp_path, monkeypatch, FIX_DIED)
    monkeypatch.setattr(mp, "_interrupted_resume_counts", lambda *a, **k: (2, 2))
    assert mp.sweep(conf_path=conf, db=db) == (1, 0)
    assert _requests(db) == [] and _ledger(tmp_path, "review-requeued") == []
    brief = mp._read_brief(_entry(mp, lease)["handle"])
    assert "resumed:    2 of 2 at this head — limit reached\n" in brief


def test_six_per_pull_request_whatever_its_head_does(mp, fc, fq, pin, tmp_path,
                                                     monkeypatch):
    lease, db, conf, _, _ = _stopped(mp, fc, tmp_path, monkeypatch, FIX_DIED)
    monkeypatch.setattr(mp, "_interrupted_resume_counts", lambda *a, **k: (0, 6))
    assert mp.sweep(conf_path=conf, db=db) == (1, 0)
    assert _requests(db) == []
    brief = mp._read_brief(_entry(mp, lease)["handle"])
    assert "resumed:    6 of 6 on this pull request — limit reached\n" in brief


def test_the_count_is_read_from_the_ledger_per_head_and_per_pull_request(
        mp, fc, fq, pin, tmp_path, monkeypatch):
    lease, db, conf, _, _ = _stopped(mp, fc, tmp_path, monkeypatch, FIX_DIED)
    assert mp._interrupted_resume_counts(REPO, 7, HEAD, db) == (0, 0)
    mp.sweep(conf_path=conf, db=db)
    assert mp._interrupted_resume_counts(REPO, 7, HEAD, db) == (1, 1)
    assert mp._interrupted_resume_counts(REPO, 7, "cafef00d", db) == (0, 1)
    assert mp._interrupted_resume_counts(REPO, 8, HEAD, db) == (0, 0)
    # a quota retry's event at the same head is not one of these
    mp._emit_review_requeued(REPO, 7, HEAD, {"kind": "session", "repo": REPO, "pr": 7,
                                             "head": HEAD, "attempt": 1, "limit": 3})
    assert mp._interrupted_resume_counts(REPO, 7, HEAD, db) == (1, 1)
    # and it does count on the shared counter ADR-0016 §7 reads
    assert mp._review_requeue_count(REPO, 7, HEAD, db) == 2


def test_the_limits_are_the_owners(mp):
    assert mp.INTERRUPTED_RESUME_LIMIT == 2
    assert mp.INTERRUPTED_RESUME_PR_LIMIT == 6


# --- the checks -----------------------------------------------------------------


def test_the_event_is_recorded_before_the_request_is_written(
        mp, fc, fq, pin, tmp_path, monkeypatch):
    lease, db, conf, _, _ = _stopped(mp, fc, tmp_path, monkeypatch, FIX_DIED)
    order = []
    real_emit, real_write = mp._emit_review_requeued, mp._write_resume_request
    monkeypatch.setattr(mp, "_emit_review_requeued",
                        lambda *a, **k: order.append("emit") or real_emit(*a, **k))
    monkeypatch.setattr(mp, "_write_resume_request",
                        lambda *a, **k: order.append("write") or real_write(*a, **k))
    mp.sweep(conf_path=conf, db=db)
    assert order == ["emit", "write"]


def test_an_event_that_cannot_be_recorded_writes_no_request(
        mp, fc, fq, pin, tmp_path, monkeypatch):
    lease, db, conf, _, _ = _stopped(mp, fc, tmp_path, monkeypatch, FIX_DIED)
    monkeypatch.setattr(mp, "_emit_review_requeued", lambda *a, **k: (False, "disk full"))
    assert mp.sweep(conf_path=conf, db=db) == (1, 0)
    assert _requests(db) == []
    assert "resume:     skipped — review-requeued not recorded: disk full\n" in (
        mp._read_brief(_entry(mp, lease)["handle"]))


@pytest.mark.parametrize("why,want", [("closed", "PR #7 is not open"),
                                      ("gone", "PR #7 not found on the forge"),
                                      ("successor", "the failed lease is no longer the plan's dispatch lease")])
def test_a_failed_check_pages_and_says_which(why, want, mp, fc, fq, pin, tmp_path,
                                             monkeypatch):
    lease, db, conf, forge, _ = _stopped(mp, fc, tmp_path, monkeypatch, FIX_DIED)
    if why == "closed":
        forge.pulls[(REPO, 7)] = _open_pr(state="closed")
    elif why == "gone":
        monkeypatch.setattr(mp, "_pull_state", lambda repo, pr: (404, None))
    else:
        monkeypatch.setattr(mp.fwatch, "dispatch_leases",
                            lambda: {(REPO, PLAN_ID): {"id": "its-successor"}})
    assert mp.sweep(conf_path=conf, db=db) == (1, 0)
    assert _requests(db) == [] and _ledger(tmp_path, "review-requeued") == []
    assert f"resume:     skipped — {want}" in mp._read_brief(_entry(mp, lease)["handle"])


def test_a_holder_that_is_still_alive_waits_without_a_page_then_resumes(
        mp, fc, fq, pin, tmp_path, monkeypatch, pages):
    """mopsus can sweep before the stopped orchestrator has exited."""
    lease, db, conf, _, alive = _stopped(mp, fc, tmp_path, monkeypatch, FIX_DIED,
                                         orphaned=False)
    assert mp.sweep(conf_path=conf, db=db) == (0, 0)
    assert pages == [] and _requests(db) == []
    assert _entry(mp, lease)["pending"] == "fix-session-killed"
    assert mp.sweep(conf_path=conf, db=db) == (0, 0)
    assert _ledger(tmp_path, "review-requeued") == [], "waiting spends no attempt"
    alive["orphaned"] = True
    assert mp.sweep(conf_path=conf, db=db) == (0, 0)
    _resumed(mp, tmp_path, db, lease, "fix-session-killed")


@pytest.mark.parametrize("why", ["forge", "slot", "review path"])
def test_a_check_that_cannot_be_made_yet_waits(why, mp, fc, fq, pin, tmp_path,
                                               monkeypatch, pages):
    lease, db, conf, _, _ = _stopped(mp, fc, tmp_path, monkeypatch, FIX_DIED)
    fd = None
    if why == "forge":
        monkeypatch.setattr(mp, "_pull_state", lambda repo, pr: (None, None))
    elif why == "slot":
        lock = mp.lib.fleet_dir() / "locks" / mp._REVIEW_LOCK
        lock.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(lock, os.O_CREAT | os.O_RDWR)
        fcntl.flock(fd, fcntl.LOCK_EX)
    else:
        monkeypatch.setattr(mp.fquota, "review_path_held", lambda repo, db=None: True)
    try:
        assert mp.sweep(conf_path=conf, db=db) == (0, 0)
    finally:
        if fd is not None:
            os.close(fd)
    assert pages == [] and _requests(db) == []
    assert _entry(mp, lease)["pending"] == "fix-session-killed"


def test_a_wait_of_over_an_hour_pages_once_with_what_it_waited_on(
        mp, fc, fq, pin, tmp_path, monkeypatch, pages):
    lease, db, conf, _, _ = _stopped(mp, fc, tmp_path, monkeypatch, FIX_DIED,
                                     orphaned=False)
    mp.sweep(conf_path=conf, db=db)
    monkeypatch.setattr(mp, "_minutes_since", lambda stamp: 61)
    assert mp.sweep(conf_path=conf, db=db) == (1, 0)
    brief = mp._read_brief(_entry(mp, lease)["handle"])
    assert ("resume:     skipped — the failed lease does not read as orphaned yet, for over "
            "60 minutes\n") in brief
    assert mp.sweep(conf_path=conf, db=db) == (0, 0)
    assert len(pages) == 1 and _requests(db) == []


def test_a_request_already_waiting_is_not_written_twice(mp, fc, fq, pin, tmp_path,
                                                        monkeypatch):
    lease, db, conf, _, _ = _stopped(mp, fc, tmp_path, monkeypatch, FIX_DIED)
    mp._write_resume_request(PLAN_ID, lease, 7, HEAD, db)
    assert mp.sweep(conf_path=conf, db=db) == (0, 0)
    assert len(_requests(db)) == 1 and _ledger(tmp_path, "review-requeued") == []
    assert _entry(mp, lease)["resumed"] is True


def test_a_request_fleet_watch_never_picks_up_pages_once(mp, fc, fq, pin, tmp_path,
                                                         monkeypatch, pages):
    lease, db, conf, _, _ = _stopped(mp, fc, tmp_path, monkeypatch, FIX_DIED)
    mp.sweep(conf_path=conf, db=db)
    assert mp.sweep(conf_path=conf, db=db) == (0, 0)      # inside the hour: nothing
    monkeypatch.setattr(mp, "_minutes_since", lambda stamp: 61)
    assert mp.sweep(conf_path=conf, db=db) == (1, 0)
    assert "not picked up by fleet-watch in 60 minutes" in (
        mp._read_brief(_entry(mp, lease)["handle"]))
    assert mp.sweep(conf_path=conf, db=db) == (0, 0)
    assert len(pages) == 1


def test_a_request_that_was_picked_up_settles_with_no_page(mp, fc, fq, pin, tmp_path,
                                                           monkeypatch, pages):
    lease, db, conf, _, _ = _stopped(mp, fc, tmp_path, monkeypatch, FIX_DIED)
    mp.sweep(conf_path=conf, db=db)
    con = sqlite3.connect(str(db))
    con.execute("UPDATE resume_request SET consumed_at='2030-01-01T00:00:00Z'")
    con.commit()
    con.close()
    monkeypatch.setattr(mp, "_minutes_since", lambda stamp: 61)
    assert mp.sweep(conf_path=conf, db=db) == (0, 0)
    assert pages == []
    assert _entry(mp, lease) == {"resumed": True, "cause": "fix-session-killed"}


# --- the three that wait on a gate ------------------------------------------------


def test_a_usage_limit_in_a_fix_round_closes_the_gate_and_resumes_when_it_opens(
        mp, fc, fq, pin, tmp_path, monkeypatch, pages):
    """Without the close the resume would run straight back into the limit,
    twice, and then page."""
    lease, db, conf, _, _ = _stopped(mp, fc, tmp_path, monkeypatch, FIX_LIMIT)
    assert mp.classify(FIX_LIMIT) == "quota-after-work"
    assert mp.sweep(conf_path=conf, db=db) == (1, 0)
    g = fq.gate("session", db)
    assert g["state"] == "closed" and g["closed_by"] == "stop" and g["evidence"] == lease
    e = _entry(mp, lease)
    assert e["held"] == "session"
    assert "held:      session closed until" in mp._read_brief(e["handle"])
    assert mp.sweep(conf_path=conf, db=db) == (0, 0)       # still closed: nothing
    assert _requests(db) == []
    n = len(pages)
    fq.open_gate("session", "owner", db=db)
    assert mp.sweep(conf_path=conf, db=db) == (0, 0)
    _resumed(mp, tmp_path, db, lease, "quota-after-work")
    assert len([p for p in pages[n:] if p.startswith("operator/")]) == 0


def test_the_same_limit_with_no_pull_request_closes_the_gate_and_is_never_requeued(
        mp, fc, fq, pin, tmp_path, monkeypatch, pages):
    """Work began, so ADR-0012 forbids the release. It was not held at all
    before; now the gate closes, and the plan still waits for the owner."""
    reason = ("session ended on a backend error after work began: API 429 after 900s "
              "— Claude usage limit reached")
    lease, db, conf, _, _ = _stopped(mp, fc, tmp_path, monkeypatch, reason, pr=None,
                                     marked=None)
    assert mp.sweep(conf_path=conf, db=db) == (1, 0)
    assert fq.gate("session", db)["state"] == "closed"
    fq.open_gate("session", "owner", db=db)
    n = len(pages)
    assert mp.sweep(conf_path=conf, db=db) == (0, 0)
    assert _requests(db) == [] and _ledger(tmp_path, "plan-requeued") == []
    assert mp.lib.read_lease(lease)["state"] == "active"
    assert set(_entry(mp, lease)) == {"handle"} and len(pages) == n


def test_a_review_held_behind_a_closed_gate_resumes_when_that_gate_opens(
        mp, fc, fq, pin, tmp_path, monkeypatch, pages):
    """ADR-0030's stop. mopsus closes nothing: the gate was closed already."""
    lease, db, conf, _, _ = _stopped(mp, fc, tmp_path, monkeypatch, REVIEW_HELD)
    fq.close("vendor:codex", None, "meter", "reading-1", db=db)
    closes = len(_ledger(tmp_path, "quota-closed"))
    assert mp.classify(REVIEW_HELD) == "review-held"
    assert mp.sweep(conf_path=conf, db=db) == (1, 0)
    assert len(_ledger(tmp_path, "quota-closed")) == closes, "mopsus closed nothing"
    e = _entry(mp, lease)
    assert e["held"] == "vendor:codex"
    assert "held:      vendor:codex closed until unknown\n" in mp._read_brief(e["handle"])
    assert mp.sweep(conf_path=conf, db=db) == (0, 0)
    assert _requests(db) == []
    fq.open_gate("vendor:codex", "owner", db=db)
    assert mp.sweep(conf_path=conf, db=db) == (0, 0)
    _resumed(mp, tmp_path, db, lease, "review-held")


REVIEW_HELD_SEAT = ("round 2: held: vendor:codex closed until 2026-11-23T00:00:00Z "
                    "(seat code_reviewer#1 sub-codex)")


def test_a_held_review_resumes_when_its_seat_moves_off_the_closed_account(
        mp, fc, fq, pin, tmp_path, monkeypatch, pages):
    """2026-11-17: `vendor:muse` closed until 11-23, the owner moved every seat
    to another account, and the stops went on waiting for Muse. The gate stays
    closed here throughout; only the orchestrator's answer changes."""
    lease, db, conf, _, _ = _stopped(mp, fc, tmp_path, monkeypatch, REVIEW_HELD_SEAT)
    fq.close("vendor:codex", None, "meter", "reading-1", db=db)
    asked = []
    hold = {"now": "held: vendor:codex closed until unknown (seat code_reviewer#1 sub-codex)"}

    def review_quota_hold(repo, position):
        asked.append((repo, position))
        return hold["now"]
    monkeypatch.setattr(mp.orch, "review_quota_hold", review_quota_hold)
    assert mp.sweep(conf_path=conf, db=db) == (1, 0)
    assert _entry(mp, lease)["held"] == "vendor:codex"
    assert mp.sweep(conf_path=conf, db=db) == (0, 0)
    assert _requests(db) == [], "the seat still spends on the closed account"
    hold["now"] = None                     # the seat moved; the gate did not open
    assert mp.sweep(conf_path=conf, db=db) == (0, 0)
    assert fq.gate("vendor:codex", db)["state"] == "closed"
    assert set(asked) == {(REPO, "code_reviewer")}
    _resumed(mp, tmp_path, db, lease, "review-held")


def test_a_held_review_whose_seat_has_already_moved_resumes_at_once(
        mp, fc, fq, pin, tmp_path, monkeypatch, pages):
    lease, db, conf, _, _ = _stopped(mp, fc, tmp_path, monkeypatch, REVIEW_HELD_SEAT)
    fq.close("vendor:codex", None, "meter", "reading-1", db=db)
    pages.clear()                          # the close pages; mopsus must not
    monkeypatch.setattr(mp.orch, "review_quota_hold", lambda repo, position: None)
    assert mp.sweep(conf_path=conf, db=db) == (0, 0)
    assert pages == []
    _resumed(mp, tmp_path, db, lease, "review-held")


@pytest.mark.parametrize("answer", ["review quota unreadable (OSError)", RuntimeError("x")])
def test_a_held_review_stays_held_when_its_seat_cannot_be_judged(
        mp, fc, fq, pin, tmp_path, monkeypatch, pages, answer):
    lease, db, conf, _, _ = _stopped(mp, fc, tmp_path, monkeypatch, REVIEW_HELD_SEAT)
    fq.close("vendor:codex", None, "meter", "reading-1", db=db)

    def review_quota_hold(repo, position):
        if isinstance(answer, Exception):
            raise answer
        return answer
    monkeypatch.setattr(mp.orch, "review_quota_hold", review_quota_hold)
    assert mp.sweep(conf_path=conf, db=db) == (1, 0)
    assert mp.sweep(conf_path=conf, db=db) == (0, 0)
    assert _entry(mp, lease)["held"] == "vendor:codex"
    assert _requests(db) == []


def test_a_held_review_that_names_no_seat_waits_for_its_gate(mp, monkeypatch):
    monkeypatch.setattr(mp.orch, "review_quota_hold", lambda repo, position: None)
    assert mp._review_still_held({"repo": REPO, "failure_reason": REVIEW_HELD}) is True
    assert mp._review_still_held({"repo": REPO, "failure_reason": REVIEW_HELD_SEAT}) is False


def test_a_held_review_whose_gate_has_already_opened_resumes_at_once(
        mp, fc, fq, pin, tmp_path, monkeypatch, pages):
    lease, db, conf, _, _ = _stopped(mp, fc, tmp_path, monkeypatch, REVIEW_HELD)
    assert mp.sweep(conf_path=conf, db=db) == (0, 0)
    assert pages == []
    _resumed(mp, tmp_path, db, lease, "review-held")


@pytest.mark.parametrize("code,killed", [("137", True), ("-9", True), ("143", True),
                                         ("128", True), ("255", True), ("1", False),
                                         ("2", False), ("3", False), ("4", False),
                                         ("127", False)])
def test_only_a_signal_exit_is_a_killed_fix_session(mp, code, killed):
    reason = (f"round 2: fix session left the head at 970622c9 — nothing was pushed "
              f"(session exit {code}). Failing tests: tests/test_x.py::test_y.")
    row = {"class": mp.classify(reason), "failure_reason": reason}
    assert mp.interruption(row) == ("fix-session-killed" if killed else None)


def test_the_scope_of_a_held_review_keeps_its_own_colons(mp):
    assert mp._review_held_scope(REVIEW_HELD) == "vendor:codex"
    assert mp._review_held_scope(
        "round 2: held: model:fable closed until 2026-11-14T05:00:00Z (seat x)") == "model:fable"
    assert mp._review_held_scope("round 1: review quota unreadable (OSError)") is None


def test_a_credential_rejected_in_a_fix_round_resumes_when_the_owner_opens_the_gate(
        mp, fc, fq, pin, tmp_path, monkeypatch, pages):
    lease, db, conf, _, _ = _stopped(mp, fc, tmp_path, monkeypatch, FIX_CREDENTIAL)
    assert mp.sweep(conf_path=conf, db=db) == (1, 0)
    assert fq.gate("credential", db)["state"] == "closed"
    assert _entry(mp, lease)["held"] == "credential" and _requests(db) == []
    fq.open_gate("credential", "owner", db=db)
    assert mp.sweep(conf_path=conf, db=db) == (0, 0)
    _resumed(mp, tmp_path, db, lease, "credential")


def test_a_gate_that_opens_while_a_check_cannot_be_made_waits_then_pages_once(
        mp, fc, fq, pin, tmp_path, monkeypatch, pages):
    lease, db, conf, _, alive = _stopped(mp, fc, tmp_path, monkeypatch, FIX_LIMIT,
                                         orphaned=False)
    mp.sweep(conf_path=conf, db=db)
    fq.open_gate("session", "owner", db=db)
    n = len(pages)
    assert mp.sweep(conf_path=conf, db=db) == (0, 0)
    e = _entry(mp, lease)
    assert e["held"] == "session" and e["resume_since"] and _requests(db) == []
    monkeypatch.setattr(mp, "_minutes_since", lambda stamp: 61)
    assert mp.sweep(conf_path=conf, db=db) == (1, 0)
    assert "does not read as orphaned yet, for over 60 minutes" in (
        mp._read_brief(_entry(mp, lease)["handle"]))
    assert len(pages) == n + 1 and "held" not in _entry(mp, lease)


def test_a_gate_that_opens_onto_a_spent_limit_pages(mp, fc, fq, pin, tmp_path,
                                                    monkeypatch, pages):
    lease, db, conf, _, _ = _stopped(mp, fc, tmp_path, monkeypatch, FIX_LIMIT)
    mp.sweep(conf_path=conf, db=db)
    fq.open_gate("session", "owner", db=db)
    monkeypatch.setattr(mp, "_interrupted_resume_counts", lambda *a, **k: (2, 2))
    n = len(pages)
    assert mp.sweep(conf_path=conf, db=db) == (1, 0)
    e = _entry(mp, lease)
    assert set(e) == {"handle"}
    assert "resumed:    2 of 2 at this head — limit reached\n" in mp._read_brief(e["handle"])
    assert len(pages) == n + 1 and _requests(db) == []

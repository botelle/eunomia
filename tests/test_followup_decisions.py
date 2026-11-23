"""Tests for the decision-recording core of bin/fleet-followups (plan 0241):
`followup_item`/`followup_issue` storage, `record_decision`'s event ordering
and idempotency, and `act_decision`'s close/keep/fix acting with a fake
forge — exercised directly against the database functions, not through a
full triage run (tests/test_fleet_followups.py covers the integration)."""
import importlib.machinery
import importlib.util
import sqlite3
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
BIN = ROOT / "bin"


def _mod():
    loader = importlib.machinery.SourceFileLoader("fleet_followups_db", str(BIN / "fleet-followups"))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("fleet_followups_db", loader))
    loader.exec_module(mod)
    return mod


@pytest.fixture
def mod():
    return _mod()


@pytest.fixture
def con(mod, tmp_path):
    c = mod.connect_db(str(tmp_path / "fleet.db"))
    yield c
    c.close()


REPO = "operator/thing"
COUNTS = {"holds": 1, "gone": 0, "unclear": 0}


# ------------------------------------------------------------------------ D1


def test_items_are_stamped_current_and_a_dropped_item_is_not(mod, con):
    rows = [{"text": "**HIGH** a", "verdict": "holds", "evidence": "e1"},
            {"text": "**LOW** b", "verdict": "gone", "evidence": "e2"}]
    mod.stamp_items(con, REPO, 1, "a" * 40, "sub-sonnet", rows, 100.0)
    items = mod.current_items(con, REPO, 1)
    assert {i["text"] for i in items} == {"a", "b"}
    assert {i["severity"] for i in items} == {"high", "low"}

    # A re-triage that drops item "b": it becomes current=0, invisible to
    # every reader, and never reaches `/api/v1/followups`.
    mod.stamp_items(con, REPO, 1, "b" * 40, "sub-sonnet",
                    [{"text": "**HIGH** a", "verdict": "gone", "evidence": "e3"}], 200.0)
    items = mod.current_items(con, REPO, 1)
    assert [i["text"] for i in items] == ["a"]
    assert items[0]["verdict"] == "gone"
    row = con.execute(
        "SELECT current FROM followup_item WHERE repo=? AND issue=? AND "
        "item_text LIKE '%b'", (REPO, 1)).fetchone()
    assert row == (0,)


def test_item_key_is_stable_across_a_severity_marker_change():
    mod = _mod()
    assert mod.item_key_of("**HIGH** same finding") == mod.item_key_of("**MEDIUM** same finding")
    assert mod.parse_severity("no marker") == ("unknown", "no marker")


def test_two_items_with_identical_text_stay_two_rows(mod, con):
    rows = [{"text": "dup", "verdict": "gone", "evidence": "e1"},
            {"text": "dup", "verdict": "holds", "evidence": "e2"}]
    mod.stamp_items(con, REPO, 1, "a" * 40, "sub-sonnet", rows, 100.0)
    items = mod.current_items(con, REPO, 1)
    assert sorted(i["verdict"] for i in items) == ["gone", "holds"]
    assert mod.current_item_counts(con, REPO, 1) == {"holds": 1, "gone": 1, "unclear": 0}

    # Re-triaged the same way: the pair keeps two rows, not one.
    mod.stamp_items(con, REPO, 1, "b" * 40, "sub-sonnet", rows, 200.0)
    assert len(mod.current_items(con, REPO, 1)) == 2


def test_backfill_parses_the_posted_table_with_no_model_session(mod, con):
    body = ("<!-- fleet-followups triage sha=" + "c" * 40 + " -->\n"
            "| # | Item | Verdict | Evidence |\n|---|---|---|---|\n"
            "| 1 | **HIGH** still broken | holds | `src/a.py:1` |\n"
            "| 2 | all fixed | gone | absent: `src/old.py` |\n")
    st = mod.IssueState(REPO, 1, {}, [], 7, {"id": 5, "body": body}, False)
    mod.backfill_items(con, st, 50.0)
    items = mod.current_items(con, REPO, 1)
    assert {i["text"] for i in items} == {"still broken", "all fixed"}
    assert {i["severity"] for i in items} == {"high", "unknown"}
    # A second call with items already current changes nothing (no model
    # session is spent twice).
    mod.backfill_items(con, st, 999.0)
    assert con.execute(
        "SELECT MAX(updated_at) FROM followup_item WHERE repo=? AND issue=?",
        (REPO, 1)).fetchone()[0] < 999.0


def test_sync_issue_states_marks_an_absent_issue_closed(mod, con):
    mod.record_followup_issue(con, REPO, 1, 7, 10.0, 10.0)
    mod.record_followup_issue(con, REPO, 2, 8, 10.0, 10.0)
    mod.sync_issue_states(con, REPO, {1}, 20.0)   # issue 2 no longer open
    states = dict(con.execute(
        "SELECT issue, issue_state FROM followup_issue WHERE repo=?", (REPO,)))
    assert states == {1: "open", 2: "closed"}


# -------------------------------------------------------------------- D2 ordering


def test_a_comment_read_twice_records_one_history_row(mod, con):
    won1 = mod.record_decision(con, REPO, 1, "keep", "comment", "500",
                               "owner-comment", 100.0, COUNTS)
    won2 = mod.record_decision(con, REPO, 1, "keep", "comment", "500",
                               "owner-comment", 100.0, COUNTS)
    assert won1 and not won2
    n = con.execute(
        "SELECT COUNT(*) FROM followup_decision_change WHERE repo=? AND issue=?",
        (REPO, 1)).fetchone()[0]
    assert n == 1


def test_an_older_comment_does_not_override_a_newer_api_decision(mod, con):
    mod.record_decision(con, REPO, 1, "close", "api", "req-2", "lynceus", 200.0, COUNTS)
    won = mod.record_decision(con, REPO, 1, "keep", "comment", "500",
                              "owner-comment", 100.0, COUNTS)
    assert not won
    cur = mod.current_decision(con, REPO, 1)
    assert cur["decision"] == "close" and cur["source"] == "api"


def test_two_decisions_with_the_same_decided_at_apply_in_history_order(mod, con):
    mod.record_decision(con, REPO, 1, "keep", "comment", "10", "owner-comment", 100.0, COUNTS)
    mod.record_decision(con, REPO, 1, "close", "comment", "11", "owner-comment", 100.0, COUNTS)
    cur = mod.current_decision(con, REPO, 1)
    assert cur["decision"] == "close" and cur["source_ref"] == "11"


def test_an_api_event_beats_a_comment_on_an_exact_tie(mod, con):
    mod.record_decision(con, REPO, 1, "keep", "comment", "9", "owner-comment", 100.0, COUNTS)
    mod.record_decision(con, REPO, 1, "fix", "api", "req-x", "lynceus", 100.0, COUNTS)
    cur = mod.current_decision(con, REPO, 1)
    assert cur["decision"] == "fix" and cur["source"] == "api"


def test_every_pair_of_events_with_the_same_decided_at_has_one_order(mod, con):
    for a_src, a_ref, b_src, b_ref in [
        ("comment", "5", "comment", "6"), ("comment", "6", "comment", "5"),
        ("api", "a", "api", "b"), ("api", "b", "api", "a"),
        ("comment", "5", "api", "a"), ("api", "a", "comment", "5"),
    ]:
        a_wins = mod._event_wins(100.0, a_src, a_ref, 100.0, b_src, b_ref)
        b_wins = mod._event_wins(100.0, b_src, b_ref, 100.0, a_src, a_ref)
        assert a_wins != b_wins


def test_a_new_decision_resets_acted_at_and_attempts(mod, con):
    mod.record_decision(con, REPO, 1, "fix", "comment", "1", "owner-comment", 100.0, COUNTS)
    mod.mark_acted(con, REPO, 1, "comment", "1")
    mod.bump_act_attempts(con, REPO, 1, "comment", "1")
    cur = mod.current_decision(con, REPO, 1)
    assert cur["acted_at"] is not None

    mod.record_decision(con, REPO, 1, "fix", "comment", "2", "owner-comment", 200.0, COUNTS)
    cur = mod.current_decision(con, REPO, 1)
    assert cur["acted_at"] is None and cur["act_attempts"] == 0


def test_mark_acted_and_bump_only_touch_the_event_being_acted_on(mod, con):
    mod.record_decision(con, REPO, 1, "fix", "comment", "1", "owner-comment", 100.0, COUNTS)
    # A newer event replaces the row before the old one's act completes.
    mod.record_decision(con, REPO, 1, "close", "comment", "2", "owner-comment", 200.0, COUNTS)
    mod.mark_acted(con, REPO, 1, "comment", "1")       # the stale event's own act
    cur = mod.current_decision(con, REPO, 1)
    assert cur["source_ref"] == "2" and cur["acted_at"] is None
    assert mod.bump_act_attempts(con, REPO, 1, "comment", "1") is None


# ------------------------------------------------------------------- D5 agreement


def test_agreement_counts_from_history(mod, con):
    mod.record_decision(con, REPO, 1, "close", "comment", "1", "owner-comment", 100.0,
                        {"holds": 0, "gone": 3, "unclear": 0})
    mod.record_decision(con, REPO, 2, "keep", "comment", "2", "owner-comment", 100.0,
                        {"holds": 2, "gone": 0, "unclear": 0})
    mod.record_decision(con, REPO, 3, "close", "comment", "3", "owner-comment", 100.0,
                        {"holds": 2, "gone": 0, "unclear": 0})   # disagrees
    result = mod.agreement(con, REPO)
    assert result == {"decisions": 3, "agreements": 2, "rate": pytest.approx(2 / 3)}


def test_agreement_on_a_missing_database_creates_nothing_and_fails(mod, tmp_path):
    db = tmp_path / "missing.db"
    with pytest.raises(mod.StoreUnreadable):
        mod.connect_db_ro(str(db))
    assert not db.exists()


# ------------------------------------------------------------------------- D3


class FakeForge:
    def __init__(self):
        self.issues = {}
        self.comments_by = {}
        self.timelines = {}
        self.closed = {}
        self.edited_state = {}

    def list_comments(self, repo, n):
        return list(self.comments_by.get((repo, n), []))

    def post_comment(self, repo, n, body):
        self.comments_by.setdefault((repo, n), []).append(
            {"id": len(self.comments_by.get((repo, n), [])) + 900, "body": body,
             "user": {"id": 999, "login": "implbot"}})
        return True

    def edit_issue(self, repo, n, body=None, state=None):
        if state is not None:
            self.edited_state[(repo, n)] = state
        return True

    def edit_comment(self, repo, cid, body):
        return True

    def get_issue(self, repo, n):
        base = {"state": "open", "title": "Follow-ups from review of #7",
                "user": {"id": 5, "login": "implbot"}}
        base.update(self.issues.get((repo, n), {}))
        if (repo, n) in self.edited_state:
            base["state"] = self.edited_state[(repo, n)]
        return 200, base

    def list_timeline(self, repo, n):
        return list(self.timelines.get((repo, n), []))


def test_keep_posts_once_and_is_idempotent_across_runs(mod, con):
    forge = FakeForge()
    st = mod.IssueState(REPO, 1, {"body": ""}, [], 7, None, False)
    mod.record_decision(con, REPO, 1, "keep", "comment", "1", "owner-comment", 100.0, COUNTS)
    decision = mod.current_decision(con, REPO, 1)
    mod.act_decision(forge, con, st, decision, lambda *a, **k: None)
    assert len(forge.comments_by[(REPO, 1)]) == 1
    assert mod.current_decision(con, REPO, 1)["acted_at"] is not None

    # Simulate the acted_at write having failed: the marker is already on
    # the forge, so the retry posts nothing and just marks it acted.
    con.execute("UPDATE followup_decision SET acted_at=NULL WHERE repo=? AND issue=?",
               (REPO, 1))
    con.commit()
    decision = mod.current_decision(con, REPO, 1)
    mod.act_decision(forge, con, st, decision, lambda *a, **k: None)
    assert len(forge.comments_by[(REPO, 1)]) == 1
    assert mod.current_decision(con, REPO, 1)["acted_at"] is not None


def test_a_close_is_final_and_a_keep_after_it_posts_nothing(mod, con):
    forge = FakeForge()
    forge.edited_state[(REPO, 1)] = "closed"     # already closed on the forge
    st = mod.IssueState(REPO, 1, {"body": ""}, [], 7, None, False)
    mod.record_decision(con, REPO, 1, "keep", "comment", "1", "owner-comment", 100.0, COUNTS)
    decision = mod.current_decision(con, REPO, 1)
    mod.act_decision(forge, con, st, decision, lambda *a, **k: None)
    assert (REPO, 1) not in forge.comments_by
    assert mod.current_decision(con, REPO, 1)["acted_at"] is not None
    assert forge.edited_state[(REPO, 1)] == "closed"     # never reopened


def test_a_close_older_than_a_hand_reopen_is_history_only(mod, con):
    forge = FakeForge()
    forge.timelines[(REPO, 1)] = [{"type": "reopened", "created_at": "2026-01-02T00:00:00Z"}]
    st = mod.IssueState(REPO, 1, {"body": ""}, [], 7,
                        {"id": 5, "body": "<!-- fleet-followups data=e30= -->"}, False)
    decided_at = mod.watch._ts_utc("2026-01-01T00:00:00Z").timestamp()
    mod.record_decision(con, REPO, 1, "close", "comment", "1", "owner-comment",
                        decided_at, COUNTS)
    decision = mod.current_decision(con, REPO, 1)
    mod.act_decision(forge, con, st, decision, lambda *a, **k: None)
    assert (REPO, 1) not in forge.comments_by
    assert (REPO, 1) not in forge.edited_state
    assert mod.current_decision(con, REPO, 1)["acted_at"] is not None


def test_a_close_that_fails_posts_no_comment_and_the_retry_closes_once(mod, con):
    """D3 "a close that fails posts no comment; the retry closes and
    comments once" — the close write itself must happen before the marked
    note, or a failed close that nonetheless posted its note would be read
    back by `_marker_posted` as a close already done (review of #1582)."""
    class FlakyClose(FakeForge):
        def __init__(self):
            super().__init__()
            self.close_attempts = 0

        def edit_issue(self, repo, n, body=None, state=None):
            if state == "closed":
                self.close_attempts += 1
                if self.close_attempts == 1:
                    return False
            return super().edit_issue(repo, n, body=body, state=state)

    forge = FlakyClose()
    st = mod.IssueState(REPO, 1, {"body": ""}, [], 7, None, False)
    mod.record_decision(con, REPO, 1, "close", "comment", "1", "owner-comment", 100.0, COUNTS)

    decision = mod.current_decision(con, REPO, 1)
    mod.act_decision(forge, con, st, decision, lambda *a, **k: None)
    assert (REPO, 1) not in forge.comments_by
    assert (REPO, 1) not in forge.edited_state
    decision = mod.current_decision(con, REPO, 1)
    assert decision["acted_at"] is None and decision["act_attempts"] == 1

    mod.act_decision(forge, con, st, decision, lambda *a, **k: None)
    assert forge.edited_state[(REPO, 1)] == "closed"
    assert len(forge.comments_by[(REPO, 1)]) == 1
    assert mod.current_decision(con, REPO, 1)["acted_at"] is not None


def test_a_close_whose_note_fails_is_not_reclosed_or_reposted_on_retry(mod, con):
    """The inverse order (close succeeds, the note fails): the issue is
    already closed on the forge by the time of the retry, so the "a close is
    final" check marks the decision acted without closing or posting
    again — never stuck retrying a close that already happened."""
    class DeadNote(FakeForge):
        def __init__(self):
            super().__init__()
            self.note_attempts = 0

        def post_comment(self, repo, n, body):
            self.note_attempts += 1
            if self.note_attempts == 1:
                return False
            return super().post_comment(repo, n, body)

    forge = DeadNote()
    st = mod.IssueState(REPO, 1, {"body": ""}, [], 7, None, False)
    mod.record_decision(con, REPO, 1, "close", "comment", "1", "owner-comment", 100.0, COUNTS)

    decision = mod.current_decision(con, REPO, 1)
    mod.act_decision(forge, con, st, decision, lambda *a, **k: None)
    assert forge.edited_state[(REPO, 1)] == "closed"
    assert (REPO, 1) not in forge.comments_by
    decision = mod.current_decision(con, REPO, 1)
    assert decision["acted_at"] is None and decision["act_attempts"] == 1

    mod.act_decision(forge, con, st, decision, lambda *a, **k: None)
    assert (REPO, 1) not in forge.comments_by      # never posted after the fact
    assert mod.current_decision(con, REPO, 1)["acted_at"] is not None


def test_close_note_names_the_source_and_time(mod, con):
    """D3: "post one marked comment naming the decision, its source and the
    time" — review of #1582."""
    forge = FakeForge()
    vc = {"id": 42, "body": "close", "user": {"id": 1, "login": "operator"}}
    forge.comments_by[(REPO, 1)] = [vc]
    st = mod.IssueState(REPO, 1, {"body": ""}, [vc], 7, None, False)
    decided_at = mod.watch._ts_utc("2026-02-03T04:05:06Z").timestamp()
    mod.record_decision(con, REPO, 1, "close", "comment", "42", "owner-comment",
                        decided_at, COUNTS)
    decision = mod.current_decision(con, REPO, 1)
    mod.act_decision(forge, con, st, decision, lambda *a, **k: None)
    note = [c["body"] for c in forge.comments_by[(REPO, 1)]
            if "Closed on the owner's" in c["body"]][0]
    assert "comment 42" in note and "2026-02-03T04:05:06Z" in note

    forge2 = FakeForge()
    st2 = mod.IssueState(REPO, 2, {"body": ""}, [], 7, None, False)
    mod.record_decision(con, REPO, 2, "close", "api", "req-1", "lynceus",
                        decided_at, COUNTS)
    decision2 = mod.current_decision(con, REPO, 2)
    mod.act_decision(forge2, con, st2, decision2, lambda *a, **k: None)
    note2 = [c["body"] for c in forge2.comments_by[(REPO, 2)]
             if "Closed on the owner's" in c["body"]][0]
    assert "Lynceus" in note2 and "2026-02-03T04:05:06Z" in note2


def test_an_unreadable_issue_read_fails_the_act_rather_than_assume_open(mod, con):
    class UnreadableIssue(FakeForge):
        def get_issue(self, repo, n):
            return 503, None
    forge = UnreadableIssue()
    st = mod.IssueState(REPO, 1, {"body": ""}, [], 7, None, False)
    mod.record_decision(con, REPO, 1, "close", "comment", "1", "owner-comment", 100.0, COUNTS)
    decision = mod.current_decision(con, REPO, 1)
    mod.act_decision(forge, con, st, decision, lambda *a, **k: None)
    assert (REPO, 1) not in forge.edited_state
    assert (REPO, 1) not in forge.comments_by
    decision = mod.current_decision(con, REPO, 1)
    assert decision["acted_at"] is None and decision["act_attempts"] == 1


def test_an_unreadable_timeline_fails_the_act_rather_than_close(mod, con):
    """review of #1582, HIGH: an unreadable timeline must never be read as
    "never reopened" — it must retry, not close."""
    class UnreadableTimeline(FakeForge):
        def list_timeline(self, repo, n):
            return None
    forge = UnreadableTimeline()
    st = mod.IssueState(REPO, 1, {"body": ""}, [], 7, None, False)
    mod.record_decision(con, REPO, 1, "close", "comment", "1", "owner-comment", 100.0, COUNTS)
    decision = mod.current_decision(con, REPO, 1)
    mod.act_decision(forge, con, st, decision, lambda *a, **k: None)
    assert (REPO, 1) not in forge.edited_state
    assert (REPO, 1) not in forge.comments_by
    decision = mod.current_decision(con, REPO, 1)
    assert decision["acted_at"] is None and decision["act_attempts"] == 1


def test_an_unreadable_comment_list_fails_the_act_rather_than_post_again(mod, con):
    """review of #1582, LOW: an unreadable comment list must never be read
    as "no marker" — a retry on the same failed read must not post twice."""
    class UnreadableComments(FakeForge):
        def __init__(self):
            super().__init__()
            self.reads = 0

        def list_comments(self, repo, n):
            self.reads += 1
            return None
    forge = UnreadableComments()
    st = mod.IssueState(REPO, 1, {"body": ""}, [], 7, None, False)
    mod.record_decision(con, REPO, 1, "keep", "comment", "1", "owner-comment", 100.0, COUNTS)
    decision = mod.current_decision(con, REPO, 1)
    mod.act_decision(forge, con, st, decision, lambda *a, **k: None)
    assert (REPO, 1) not in forge.comments_by
    decision = mod.current_decision(con, REPO, 1)
    assert decision["acted_at"] is None and decision["act_attempts"] == 1
    assert forge.reads == 1


def test_a_pre_deploy_fix_note_is_not_posted_again_on_the_first_run(mod, con):
    """D2/DoD: a `fix` comment the pre-0241 code already answered with the
    legacy `fix-pending` note counts as acted on the first run after
    deploy (review of #1582)."""
    forge = FakeForge()
    legacy = {"id": 50, "body": "<!-- fleet-followups fix-pending -->\n"
              "`fix` is not built yet (plan 0084); the issue stays as it is.",
              "user": {"id": 999, "login": "implbot"}}
    forge.comments_by[(REPO, 1)] = [legacy]
    st = mod.IssueState(REPO, 1, {"body": ""}, [legacy], 7, None, False)
    mod.record_decision(con, REPO, 1, "fix", "comment", "40", "owner-comment", 100.0, COUNTS)
    decision = mod.current_decision(con, REPO, 1)
    mod.act_decision(forge, con, st, decision, lambda *a, **k: None)
    assert len(forge.comments_by[(REPO, 1)]) == 1          # no second note
    assert mod.current_decision(con, REPO, 1)["acted_at"] is not None


def test_a_failed_act_is_retried_then_pages_at_three_attempts(mod, con):
    class Dead(FakeForge):
        def post_comment(self, repo, n, body):
            return False
    forge = Dead()
    st = mod.IssueState(REPO, 1, {"body": ""}, [], 7, None, False)
    mod.record_decision(con, REPO, 1, "keep", "comment", "1", "owner-comment", 100.0, COUNTS)
    pages = []
    orig_notify = mod.watch.notify
    mod.watch.notify = lambda title, body, *a, **k: pages.append((title, body))
    try:
        for _ in range(3):
            decision = mod.current_decision(con, REPO, 1)
            mod.act_decision(forge, con, st, decision, lambda *a, **k: None)
    finally:
        mod.watch.notify = orig_notify
    assert mod.current_decision(con, REPO, 1)["act_attempts"] == 3
    assert len(pages) == 1

    # A new decision resets the count.
    mod.record_decision(con, REPO, 1, "fix", "comment", "2", "owner-comment", 200.0, COUNTS)
    assert mod.current_decision(con, REPO, 1)["act_attempts"] == 0


# ----------------------------------------------------------------------- D5 API


def test_record_api_decision_requires_request_id_and_validates_decision(mod, con):
    status, body = mod.record_api_decision(con, lambda: None, REPO, 1, "close", None, [REPO])
    assert status == 400
    status, body = mod.record_api_decision(con, lambda: None, REPO, 1, "nope", "r1", [REPO])
    assert status == 422


def test_record_api_decision_refuses_an_untriaged_issue(mod, con):
    forge = FakeForge()
    forge.issues[(REPO, 1)] = {"state": "open", "title": "Follow-ups from review of #7",
                               "user": {"id": 5, "login": "implbot"}}
    status, body = mod.record_api_decision(
        con, lambda: forge, REPO, 1, "close", "r1", [REPO])
    assert status == 409 and "not triaged" in body["error"]


def test_record_api_decision_404s_a_repo_not_covered_or_a_wrong_number(mod, con):
    mod.stamp_items(con, REPO, 1, "a" * 40, None,
                    [{"text": "x", "verdict": "holds"}], 1.0)
    status, _ = mod.record_api_decision(con, lambda: FakeForge(), REPO, 1, "close",
                                        "r1", ["other/repo"])
    assert status == 404


def test_request_id_reuse_is_one_event_and_a_mismatch_is_409(mod, con):
    forge = FakeForge()
    forge.get_issue = lambda repo, n: (
        200, {"state": "open", "title": "Follow-ups from review of #7",
              "user": {"id": 5, "login": "implbot"}})
    mod.stamp_items(con, REPO, 1, "a" * 40, None,
                    [{"text": "x", "verdict": "holds"}], 1.0)
    s1, b1 = mod.record_api_decision(con, lambda: forge, REPO, 1, "close", "r1", [REPO])
    assert s1 == 201
    s2, b2 = mod.record_api_decision(con, lambda: forge, REPO, 1, "close", "r1", [REPO])
    assert s2 == 200 and b2 == b1
    s3, _ = mod.record_api_decision(con, lambda: forge, REPO, 1, "keep", "r1", [REPO])
    assert s3 == 409

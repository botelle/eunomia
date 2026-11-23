"""Tests for bin/fleet-merge's check `t5 meeting` (plan 0228 D4, amended by
plan 0249 D1b): a `tests` PR merges only once `eunomia/meeting` on its head
is `success`, was created by the `agent_merger` account — check 7's rule,
reused, not a second copy of it — AND its description starts with `met:`,
the one `_lane_result` writes for a real meeting result. Against the fake
forge and doubles in tests/test_fleet_merge.py.
"""
import pytest

from test_fleet_merge import env, merge, run, tests_pr  # noqa: F401


def meeting_status(env, state="success", who="mergebot", id_=3):
    env.statuses = [s for s in env.statuses if s["context"] != "eunomia/meeting"]
    env.statuses.append({"id": id_, "context": "eunomia/meeting", "status": state,
                         "creator": {"login": who}, "description": "met: 1 passed"})


def test_meeting_success_from_merger_merges(env):
    tests_pr(env)
    out = run(env)
    assert env.merges == [(7, "a" * 40)]


@pytest.mark.parametrize("setup,reason_substr", [
    ("absent", "no eunomia/meeting status on the head"),
    ("failure", "eunomia/meeting is failure"),
    ("pending", "eunomia/meeting is pending"),
    ("author", "eunomia/meeting was created by implbot"),
])
def test_meeting_not_satisfied_blocks_at_t5_no_page(env, setup, reason_substr):
    tests_pr(env)
    if setup == "absent":
        env.statuses = [s for s in env.statuses if s["context"] != "eunomia/meeting"]
    elif setup == "author":
        meeting_status(env, state="success", who="implbot")
    else:
        meeting_status(env, state=setup)
    out = run(env)
    assert env.merges == []
    assert "t5 meeting" in out and reason_substr in out
    assert env.pages == []


def test_merger_success_then_later_foreign_success_blocks(env):
    tests_pr(env)
    meeting_status(env, state="success", who="mergebot", id_=3)
    env.statuses.append({"id": 4, "context": "eunomia/meeting", "status": "success",
                         "creator": {"login": "implbot"}})
    out = run(env)
    assert env.merges == []
    assert "t5 meeting" in out


def test_tests_pr_without_the_status_does_not_merge_even_when_main_does_not_require_it(env):
    tests_pr(env)
    # `tests_pr`'s own `status_check_contexts` (`["CI / tests"]`) already
    # does not name `eunomia/meeting` — main requires nothing of it here —
    # yet check `t5` holds the PR on its absence regardless.
    env.statuses = [s for s in env.statuses if s["context"] != "eunomia/meeting"]
    out = run(env)
    assert env.merges == []
    assert "t5 meeting" in out


def test_src_pr_without_the_status_merges_when_main_does_not_require_it(env):
    # decide_src never asks for eunomia/meeting (D4 boundary).
    env.statuses = [s for s in env.statuses if s["context"] != "eunomia/meeting"]
    run(env)
    assert env.merges == [(7, "a" * 40)]


# ------------------------------------------------- D1b: a `met:` result only

@pytest.mark.parametrize("description", [
    "not a lane: hand-filed tests PR, owner merge",   # D1's hand-filed tests PR
    "not a lane pull request",                        # today's NOT_LANE
    "",
])
def test_meeting_success_without_a_met_description_blocks_at_t5_no_page(env, description):
    """rev2bot's H1 sequence (eunomia#1634): a `tests` PR by implbot on a
    non-`agent/tests/` branch, with `Tests-for: <a ready plan>`, only
    `tests/lane/` files, both approvals at the head, CI green, and the
    latest `eunomia/meeting` mergebot's `success` with a description that is
    not a meeting result. `t5 meeting` refuses it; nothing merges, nothing
    pages."""
    tests_pr(env)
    env.statuses = [s for s in env.statuses if s["context"] != "eunomia/meeting"]
    env.statuses.append({"id": 3, "context": "eunomia/meeting", "status": "success",
                         "creator": {"login": "mergebot"}, "description": description})
    out = run(env)
    assert env.merges == []
    assert "t5 meeting" in out and "not a meeting result" in out
    assert env.pages == []


def test_meeting_success_with_a_met_description_still_merges(env):
    tests_pr(env)
    meeting_status(env, state="success", who="mergebot")
    out = run(env)
    assert env.merges == [(7, "a" * 40)]

"""Tests for plan 0229 D1/D2 in bin/fleet-merge: a lane that met its
implementation lands with no human step (D1), and one that can never land is
closed and filed (D2).

Same fake forge and fixtures as test_fleet_merge.py (`env`, `tests_pr`,
`findings`, `put_findings`, `write_main_health`): only the transport grows the
issue/comment/pull-PATCH endpoints D1 and D2 need, so the doubles are extended
here rather than restated.
"""
import re

import pytest

from test_fleet_merge import (BASE, HEAD, OWN, PLAN, REPO, TIP, env, findings, merge,
                              plan_text, put_findings, run, tests_pr, write_main_health)  # noqa: F401

IMPL_PR_NUM = 5


@pytest.fixture
def lenv(env, monkeypatch):
    """`env`, wired for D1/D2: a `tests` PR, and a fake `_request`/comment
    transport for the issue and pull-request writes neither D1 nor D2 had a
    double for before this plan."""
    tests_pr(env)
    fake = env
    monkeypatch.setattr(merge.time, "sleep", lambda s: None)
    monkeypatch.setattr(merge.watch, "newest_closed_marked_pr",
                        lambda repo, plan_id, token: {"number": IMPL_PR_NUM, "merged": True})
    fake.issues = {}
    fake.next_issue = [500]
    fake.comments = {}
    fake.next_comment = [900]
    fake.pull_patches = []

    def get_pull(repo, n):
        # Forgejo reports a WIP-titled PR as not mergeable (round-3
        # finding), recomputed fresh on every read from the current title —
        # never a static field a test sets once — so a case that drops the
        # prefix and re-reads sees `mergeable` flip to True.
        pr = dict(fake.pr)
        pr["mergeable"] = not bool(merge._WIP_RE.match(pr.get("title") or ""))
        return 200, pr

    monkeypatch.setattr(fake, "get_pull", get_pull, raising=False)

    def _request(method, path, query=None, body=None):
        if method == "GET" and path == f"/repos/{REPO}/issues":
            page = (query or {}).get("page", 1)
            if page != 1:
                return 200, []
            return 200, sorted((dict(it) for it in fake.issues.values()),
                               key=lambda it: it["number"])
        if method == "POST" and path == f"/repos/{REPO}/issues":
            num = fake.next_issue[0]
            fake.next_issue[0] += 1
            issue = {"number": num, "user": {"login": "mergebot"},
                     "body": (body or {}).get("body", ""), "state": "open"}
            fake.issues[num] = issue
            return 201, dict(issue)
        m = re.match(rf"^/repos/{re.escape(REPO)}/issues/(\d+)$", path)
        if method == "PATCH" and m:
            issue = fake.issues.get(int(m.group(1)))
            if issue is None:
                return 404, None
            issue.update(body or {})
            return 200, dict(issue)
        m = re.match(rf"^/repos/{re.escape(REPO)}/pulls/(\d+)$", path)
        if method == "PATCH" and m:
            fake.pull_patches.append(dict(body or {}))
            fake.pr.update(body or {})
            return 200, dict(fake.pr)
        raise AssertionError(f"unexpected _request {method} {path}")

    def create_issue_comment(repo, n, body_text):
        cid = fake.next_comment[0]
        fake.next_comment[0] += 1
        fake.comments.setdefault(n, []).append({"id": cid, "body": body_text})
        return 201, {"id": cid, "body": body_text}

    def list_issue_comments(repo, n, since=None, page=1, limit=50):
        # Real Forgejo ignores `page`/`limit` on this endpoint and always
        # returns the whole thread (round-2 finding 8) — the old fake's
        # "page 2+ is empty" was paging the API does not have.
        return 200, list(fake.comments.get(n, []))

    monkeypatch.setattr(fake, "_request", _request, raising=False)
    monkeypatch.setattr(fake, "create_issue_comment", create_issue_comment, raising=False)
    monkeypatch.setattr(fake, "list_issue_comments", list_issue_comments, raising=False)
    return fake


def comment_bodies(fake, num):
    return [c["body"] for c in fake.comments.get(num, [])]


# --------------------------------------------------------------- D1: landing
@pytest.mark.parametrize("prefix", ["WIP: ", "[WIP] ", "wip: ", "[wip] "])
def test_wip_prefix_dropped_and_merged(lenv, prefix):
    lenv.pr["title"] = f"{prefix}tests: {PLAN} via r"
    run(lenv)
    assert lenv.merges == [(7, HEAD)]
    assert lenv.pull_patches == [{"title": f"tests: {PLAN} via r"}]


def test_wip_prefix_drop_then_second_pass_no_second_patch(lenv):
    lenv.pr["title"] = f"WIP: tests: {PLAN} via r"
    out = run(lenv)
    assert lenv.merges == [(7, HEAD)]
    assert "dropped WIP prefix" in out
    assert len(lenv.pull_patches) == 1


def test_no_wip_prefix_merges_as_before(lenv):
    lenv.pr["title"] = f"tests: {PLAN} via r"
    out = run(lenv)
    assert lenv.merges == [(7, HEAD)]
    assert lenv.pull_patches == []
    assert "all checks hold" in out


def test_head_moves_between_patch_and_reread_aborts_merge(lenv, monkeypatch):
    lenv.pr["title"] = f"WIP: tests: {PLAN} via r"
    orig = lenv._request

    def racing_request(method, path, query=None, body=None):
        status, obj = orig(method, path, query=query, body=body)
        if method == "PATCH" and path == f"/repos/{REPO}/pulls/7" and "title" in (body or {}):
            lenv.pr["head"] = {"sha": "c" * 40}
        return status, obj

    monkeypatch.setattr(lenv, "_request", racing_request, raising=False)
    run(lenv)
    assert lenv.merges == []


def test_check11_refuses_after_patch_then_next_pass_merges_with_no_second_patch(lenv):
    lenv.pr["title"] = f"WIP: tests: {PLAN} via r"
    write_main_health(lenv.tmp, state="red")
    run(lenv)
    assert lenv.merges == []
    assert len(lenv.pull_patches) == 1
    write_main_health(lenv.tmp, state="green")
    run(lenv)
    assert lenv.merges == [(7, HEAD)]
    assert len(lenv.pull_patches) == 1


def test_draft_plan_passes_t2(lenv):
    lenv.main_plans[PLAN] = plan_text("draft")
    run(lenv)
    assert lenv.merges == [(7, HEAD)]


# --------------------------------------------------------------- D2: closing
def test_abandoned_plan_closed_with_no_issue(lenv):
    lenv.main_plans[PLAN] = plan_text("abandoned")
    run(lenv)
    assert lenv.merges == []
    assert lenv.pr.get("state") == "closed"
    assert lenv.issues == {}
    bodies = comment_bodies(lenv, 7)
    assert any("lane-closed-unlanded " in b and "abandoned" in b for b in bodies)
    assert any("lane-closed-unlanded-confirmed " in b for b in bodies)


def withhold_with_comment(env):
    env.reviews = [env.reviews[0],
                  {"id": 9, "user": {"login": "rev2bot"}, "state": "COMMENT",
                   "commit_id": HEAD, "body": "concerns"}]


def withhold_with_request_changes(env):
    env.reviews = [env.reviews[0],
                  {"id": 9, "user": {"login": "rev2bot"}, "state": "REQUEST_CHANGES",
                   "commit_id": HEAD}]


@pytest.mark.parametrize("withhold", [withhold_with_comment, withhold_with_request_changes])
def test_withheld_lane_closed_in_order(lenv, withhold):
    withhold(lenv)
    run(lenv)
    assert lenv.merges == []
    assert lenv.pr.get("state") == "closed"
    assert len(lenv.issues) == 1
    issue = next(iter(lenv.issues.values()))
    assert f"<!-- lane=7 head={HEAD} -->" in issue["body"]
    bodies = comment_bodies(lenv, 7)
    assert any("lane-closed-unlanded " in b and f"{REPO}#{issue['number']}" in b
              and f"/{REPO}/pulls/7" in b for b in bodies)
    assert any("lane-closed-unlanded-confirmed " in b for b in bodies)


def test_withheld_lane_with_implementation_still_open_writes_nothing(lenv, monkeypatch):
    withhold_with_comment(lenv)
    monkeypatch.setattr(merge.watch, "newest_closed_marked_pr",
                        lambda repo, plan_id, token: {"number": IMPL_PR_NUM, "merged": False})
    run(lenv)
    assert lenv.merges == []
    assert lenv.pr.get("state") != "closed"
    assert lenv.issues == {}
    assert lenv.comments == {}


def test_issue_write_fails_whole_pass_then_succeeds_with_one_line(lenv, monkeypatch):
    withhold_with_comment(lenv)
    orig = lenv._request

    def failing(method, path, query=None, body=None):
        if method == "POST" and path == f"/repos/{REPO}/issues":
            return 500, None
        return orig(method, path, query=query, body=body)

    monkeypatch.setattr(lenv, "_request", failing, raising=False)
    run(lenv)
    assert lenv.pr.get("state") != "closed"
    assert lenv.issues == {}

    monkeypatch.setattr(lenv, "_request", orig, raising=False)
    run(lenv)
    assert lenv.pr.get("state") == "closed"
    assert len(lenv.issues) == 1
    issue = next(iter(lenv.issues.values()))
    assert issue["body"].count(f"<!-- lane=7 head={HEAD} -->") == 1


def test_close_succeeds_confirm_fails_then_next_pass_posts_only_confirm(lenv, monkeypatch):
    withhold_with_comment(lenv)
    orig_create = lenv.create_issue_comment

    def failing_comment(repo, n, body_text):
        if "lane-closed-unlanded-confirmed" in body_text:
            return 0, None
        return orig_create(repo, n, body_text)

    monkeypatch.setattr(lenv, "create_issue_comment", failing_comment, raising=False)
    run(lenv)
    assert lenv.pr.get("state") == "closed"
    bodies = comment_bodies(lenv, 7)
    assert any("lane-closed-unlanded " in b for b in bodies)
    assert not any("lane-closed-unlanded-confirmed " in b for b in bodies)
    before = len(lenv.comments.get(7, []))

    monkeypatch.setattr(lenv, "create_issue_comment", orig_create, raising=False)
    run(lenv)
    after = comment_bodies(lenv, 7)
    assert any("lane-closed-unlanded-confirmed " in b for b in after)
    assert len(after) == before + 1


def test_confirmed_marker_at_head_leaves_lane_alone(lenv):
    withhold_with_comment(lenv)
    lenv.comments[7] = [{"id": 1, "body":
                        f"<!-- eunomia:lane-closed-unlanded-confirmed plan={PLAN} head={HEAD} -->"}]
    run(lenv)
    assert lenv.pr.get("state") != "closed"
    assert lenv.issues == {}
    assert len(lenv.comments[7]) == 1


def test_0176_confirmed_marker_at_head_leaves_lane_alone(lenv):
    withhold_with_comment(lenv)
    lenv.comments[7] = [{"id": 1, "body":
                        f"<!-- eunomia:lane-closed-confirmed plan={PLAN} head={HEAD} -->"}]
    run(lenv)
    assert lenv.pr.get("state") != "closed"
    assert lenv.issues == {}
    assert len(lenv.comments[7]) == 1


def test_two_withheld_lanes_one_issue_two_lines(lenv, monkeypatch):
    withhold_with_comment(lenv)
    run(lenv)
    assert len(lenv.issues) == 1

    # A second lane PR (#11), same plan, also withheld at its own head.
    other_head = "d" * 40
    other_pr = dict(lenv.pr, number=11, head={"sha": other_head})
    monkeypatch.setattr(lenv, "list_pulls",
                        lambda repo, state="all", page=1, limit=50, sort=None:
                        (200, ([{"number": 7}, {"number": 11}] if page == 1 else [])))
    pulls = {7: lenv.pr, 11: other_pr}
    monkeypatch.setattr(lenv, "get_pull", lambda repo, n: (200, dict(pulls[n])))
    monkeypatch.setattr(lenv, "list_reviews",
                        lambda repo, n, page=1, limit=50:
                        (200, (lenv.reviews if page == 1 else [])) if n == 7 else
                        (200, ([lenv.reviews[0], dict(lenv.reviews[1], commit_id=other_head)]
                              if page == 1 else [])))
    run(lenv)
    assert len(lenv.issues) == 1
    issue = next(iter(lenv.issues.values()))
    assert f"<!-- lane=7 head={HEAD} -->" in issue["body"]
    assert f"<!-- lane=11 head={other_head} -->" in issue["body"]


# ------------------------------------------- D2: round-2 findings regressions
def test_confirm_retried_even_once_the_pr_drops_from_the_open_list(lenv, monkeypatch):
    """Round-2 finding 1: `once()` lists only OPEN pull requests, so the
    confirm write must not depend on the closed lane ever reappearing
    there."""
    withhold_with_comment(lenv)
    orig_create = lenv.create_issue_comment

    def failing_comment(repo, n, body_text):
        if "lane-closed-unlanded-confirmed" in body_text:
            return 0, None
        return orig_create(repo, n, body_text)

    monkeypatch.setattr(lenv, "create_issue_comment", failing_comment, raising=False)
    run(lenv)
    assert lenv.pr.get("state") == "closed"
    assert not any("lane-closed-unlanded-confirmed " in b for b in comment_bodies(lenv, 7))

    # A real `list_pulls(state="open")` would no longer return a closed PR
    # at all — unlike the base fake, which ignores `state`.
    monkeypatch.setattr(lenv, "list_pulls",
                        lambda repo, state="all", page=1, limit=50, sort=None: (200, []))
    monkeypatch.setattr(lenv, "create_issue_comment", orig_create, raising=False)
    run(lenv)
    assert any("lane-closed-unlanded-confirmed " in b for b in comment_bodies(lenv, 7))


def test_reopen_before_confirm_lands_is_never_reclosed(lenv, monkeypatch):
    """Round-2 finding 1: a lane D2 closed but could not yet confirm must
    not be re-closed on a later pass if a person reopens it before the
    confirm retry lands — the reopen guard's own marker was never posted,
    so the pending-confirm record is what has to stop a second close."""
    withhold_with_comment(lenv)
    orig_create = lenv.create_issue_comment

    def failing_comment(repo, n, body_text):
        if "lane-closed-unlanded-confirmed" in body_text:
            return 0, None
        return orig_create(repo, n, body_text)

    monkeypatch.setattr(lenv, "create_issue_comment", failing_comment, raising=False)
    run(lenv)
    assert lenv.pr.get("state") == "closed"
    before = len(lenv.pull_patches)

    monkeypatch.setattr(lenv, "create_issue_comment", orig_create, raising=False)
    lenv.pr["state"] = "open"            # a person reopened it
    run(lenv)
    assert lenv.pr.get("state") == "open"
    assert len(lenv.pull_patches) == before   # never PATCHed closed again
    assert any("lane-closed-unlanded-confirmed " in b for b in comment_bodies(lenv, 7))


def test_preclose_get_pull_failure_never_fakes_a_confirm(lenv, monkeypatch):
    """Round-2 finding 2: an unreadable pre-close read must page and leave
    the lane for the next pass, never fall through to posting "Confirmed:
    the close above completed" for a close that was never attempted."""
    withhold_with_comment(lenv)
    orig_get_pull = lenv.get_pull
    calls = {"n": 0}

    def flaky_get_pull(repo, n):
        calls["n"] += 1
        if calls["n"] == 1:
            return orig_get_pull(repo, n)   # _handle's own read of the PR
        return 500, None                    # the pre-close read, below

    monkeypatch.setattr(lenv, "get_pull", flaky_get_pull, raising=False)
    run(lenv)
    assert lenv.pr.get("state") != "closed"
    bodies = comment_bodies(lenv, 7)
    assert any("lane-closed-unlanded " in b for b in bodies)
    assert not any("lane-closed-unlanded-confirmed " in b for b in bodies)
    assert len(lenv.pages) == 1


def test_withheld_lane_outside_lane_prefix_is_not_closed_by_d2(lenv):
    """Round-2 finding 3: D2 must never act on a pull request that merely
    carries a `Tests-for:` line without the shape of a lane (here, a file
    outside `tests/lane/`) — it falls through to `decide_tests`'s own
    ordinary refusal instead."""
    withhold_with_comment(lenv)
    lenv.files = [{"filename": "bin/something"}]
    run(lenv)
    assert lenv.pr.get("state") != "closed"
    assert lenv.issues == {}
    assert lenv.comments == {}


def test_withheld_lane_by_wrong_author_is_not_closed_by_d2(lenv):
    """Round-2 finding 3: D2 must never act on a `Tests-for:` pull request
    authored by someone other than the lane wrapper's own account."""
    withhold_with_comment(lenv)
    lenv.pr["user"] = {"login": "rev2bot"}   # a reviewer, not the lane wrapper
    run(lenv)
    assert lenv.pr.get("state") != "closed"
    assert lenv.issues == {}
    assert lenv.comments == {}


def test_impl_merged_check_cached_within_a_pass_and_across_passes(lenv, monkeypatch):
    """Round-2 finding 7: checking whether the plan's implementation has
    merged must not re-walk the whole PR issues index for a second
    withheld lane of the same plan in the same pass, nor ever again once
    it is found merged."""
    withhold_with_comment(lenv)
    calls = []

    def counting(repo, plan_id, token):
        calls.append(plan_id)
        return {"number": IMPL_PR_NUM, "merged": True}

    monkeypatch.setattr(merge.watch, "newest_closed_marked_pr", counting)

    other_head = "d" * 40
    other_pr = dict(lenv.pr, number=11, head={"sha": other_head})
    monkeypatch.setattr(lenv, "list_pulls",
                        lambda repo, state="all", page=1, limit=50, sort=None:
                        (200, ([{"number": 7}, {"number": 11}] if page == 1 else [])))
    pulls = {7: lenv.pr, 11: other_pr}
    monkeypatch.setattr(lenv, "get_pull", lambda repo, n: (200, dict(pulls[n])))
    monkeypatch.setattr(lenv, "list_reviews",
                        lambda repo, n, page=1, limit=50:
                        (200, (lenv.reviews if page == 1 else [])) if n == 7 else
                        (200, ([lenv.reviews[0], dict(lenv.reviews[1], commit_id=other_head)]
                              if page == 1 else [])))
    run(lenv)
    assert len(calls) == 1          # two withheld lanes, one plan, one walk this pass

    run(lenv)
    assert len(calls) == 1          # merged once is remembered forever


def test_critical_repo_untouched_by_d1_and_d2(lenv, monkeypatch):
    lenv.pr["title"] = f"WIP: tests: {PLAN} via r"
    monkeypatch.setattr(merge, "autonomy", lambda repo: "critical")
    run(lenv)
    assert lenv.merges == [] and lenv.pull_patches == []
    assert lenv.issues == {} and lenv.comments == {}

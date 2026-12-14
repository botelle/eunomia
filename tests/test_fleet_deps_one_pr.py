"""Plan 0267 D1: `fleet-deps pr <repo> <n>` judges one PR with the same
function `once()` uses, and posts nothing it should not."""
import pytest

from test_fleet_deps import REPO, deps, env, plan_text, pr  # noqa: F401

CASES = {
    "plan build": ("Plan: 0100-a", {"0100-a": plan_text("0100-a")}, ["bin/x"]),
    "lane": ("Plan: 0101-b\nLane: x", {"0101-b": plan_text("0101-b")}, ["bin/y"]),
    "plan filing": ("filing", {"0102-c": plan_text("0102-c", "draft")},
                    ["plans/0102-c.md"]),
    "no plan": ("just docs", {}, ["docs/a.md"]),
}


def _open(fake, number):
    p = next(p for p in fake.prs if p["number"] == number)
    fake.get_pull = lambda repo, n: (200, {
        "number": n, "state": p.get("state", "open"), "body": p["body"],
        "base": {"ref": p.get("base", "main")}, "head": {"sha": p["sha"]}})


@pytest.mark.parametrize("name", CASES)
def test_pr_posts_what_once_posts(env, tmp_path, name):
    body, plans, files = CASES[name]
    env.plans.update(plans)
    pr(env, 7, body, files=files)
    _open(env, 7)
    assert deps.once() == 0
    swept = sorted(env.posts)
    env.posts.clear()
    env.statuses.clear()
    assert deps.main(["pr", REPO, "7"]) == 0
    assert sorted(env.posts) == swept
    assert env.posts


@pytest.mark.parametrize("what", ["unlisted", "closed", "base"])
def test_pr_posts_nothing_when_it_should_not(env, what):
    pr(env, 7, "x")
    repo = REPO
    if what == "unlisted":
        repo = "operator/other"
    else:
        env.prs[0]["state" if what == "closed" else "base"] = (
            "closed" if what == "closed" else "dev")
    _open(env, 7)
    deps.main(["pr", repo, "7"])
    assert env.posts == []


def test_pr_refuses_when_not_the_agent_merger(env):
    pr(env, 7, "x")
    _open(env, 7)
    env.login = "someone-else"
    assert deps.main(["pr", REPO, "7"]) == 2
    assert env.posts == []


def test_pr_leaves_another_prs_pending_marker(env):
    env.plans["0100-a"] = None            # unreadable -> pending + marker
    pr(env, 1, "Plan: 0100-a")
    pr(env, 2, "no plan")
    _open(env, 2)
    deps.once()
    marker = deps._marker(f"{REPO.replace('/', '-')}--1")
    assert marker.exists()
    deps.main(["pr", REPO, "2"])
    assert marker.exists()


def test_a_second_run_at_the_same_head_posts_nothing(env):
    pr(env, 7, "x")
    _open(env, 7)
    deps.main(["pr", REPO, "7"])
    n = len(env.posts)
    assert n
    deps.main(["pr", REPO, "7"])
    assert len(env.posts) == n

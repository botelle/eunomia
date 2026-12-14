"""Plan 0212: `eunomia/plan-status`, posted by `bin/fleet-deps` — red when a
PR carries `Plan: <id>` but neither sets the plan `done` nor says the build
is partial. Built on `test_fleet_deps`'s fake forge, extended so the head
and the base commit can hold different plans."""
import pytest

import test_fleet_deps as tfd
from test_fleet_deps import deps, plan_text, REPO

SC = deps.STATUS_CONTEXT
PID = "0999-x"


class Forge(tfd.FakeForge):
    def __init__(self):
        super().__init__()
        self.head_plans = {}       # id -> text, at the PR head; default: base
        self.list_files_calls = 0
        self.contents_calls = 0
        self.tree_calls = 0
        self.statuses_ok = True

    def _plans_at(self, sha):
        return self.head_plans if sha.startswith("sha") else self.plans

    def list_pulls(self, repo, state="all", page=1, limit=50, sort=None):
        st, body = super().list_pulls(repo, state, page, limit, sort)
        for b in body or []:
            b["base"]["sha"] = "basesha"
        return st, body

    def list_pull_files(self, *a, **k):
        self.list_files_calls += 1
        return super().list_pull_files(*a, **k)

    def get_contents(self, *a, **k):
        self.contents_calls += 1
        return super().get_contents(*a, **k)

    def get_git_tree(self, repo, sha):
        self.tree_calls += 1
        if sha.startswith("plans-tree-"):
            plans = self._plans_at(sha[len("plans-tree-"):])
            return 200, {"truncated": False, "tree": [
                {"path": f"{i}.md", "type": "blob", "sha": self._sha_for(t)}
                for i, t in plans.items()]}
        return 200, {"truncated": False,
                     "tree": [{"path": "plans", "type": "tree", "sha": f"plans-tree-{sha}"}]}

    def get_git_blob(self, repo, sha):
        for plans in (self.plans, self.head_plans):
            for t in plans.values():
                if t is not None and sha == self._sha_for(t):
                    import base64
                    return 200, {"content": base64.b64encode(t.encode()).decode()}
        return 404, None

    def list_statuses(self, repo, sha, page=1, limit=50):
        if not self.statuses_ok:
            return 500, None
        return super().list_statuses(repo, sha, page, limit)

    def sp(self):
        return [p for p in self.posts if p[3] == SC]


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("EUNOMIA_FLEET_DIR", str(tmp_path))
    fake = Forge()
    pages = []
    monkeypatch.setattr(deps, "_forge", lambda token: fake)
    monkeypatch.setattr(deps.watch, "_forge", lambda token: fake)
    monkeypatch.setattr(deps, "_token", lambda: ("tok", ""))
    monkeypatch.setattr(deps.watch, "conf_repos", lambda: ([REPO], [REPO]))
    monkeypatch.setattr(deps.watch, "notify",
                        lambda title, body, label=None: pages.append((title, body)) or True)
    fake.pages = pages
    return fake


def run(env, body, base=None, head=None, files=None):
    env.plans.update(base or {})
    env.head_plans = dict(env.plans)
    env.head_plans.update(head or {})
    if files is None:
        files = [f"plans/{i}.md" for i in (head or {})]
    tfd.pr(env, 1, body, files=files)
    assert deps.once() == 0
    got = env.sp()
    return got[-1][1:3] if got else None


def test_no_plan_line(env):
    assert run(env, "plain") == ("success", "no Plan: line")


def test_flipped_to_done_in_pr(env):
    got = run(env, f"Plan: {PID}", base={PID: plan_text(PID)},
              head={PID: plan_text(PID, "done")})
    assert got == ("success", f"plan {PID}: ready → done in this PR")


@pytest.mark.parametrize("status", ["done", "abandoned"])
def test_already_closed_on_main(env, status):
    got = run(env, f"Plan: {PID}", base={PID: plan_text(PID, status)})
    assert got == ("success", f"plan {PID} is already {status} on main")


def test_partial_with_remainder(env):
    got = run(env, f"Plan: {PID}\nPlan-partial: {PID}\nRemainder: 0213-y",
              base={PID: plan_text(PID)})
    assert got == ("success", f"plan {PID} partial — remainder: 0213-y")


def test_partial_without_remainder(env):
    got = run(env, f"Plan: {PID}\nPlan-partial: {PID}", base={PID: plan_text(PID)})
    assert got == ("failure", f"Plan-partial: {PID} needs a Remainder: line")


def test_plan_left_ready_unchanged(env):
    got = run(env, f"Plan: {PID}", base={PID: plan_text(PID)})
    assert got[0] == "failure" and got[1].startswith(f"plan {PID} stays ready:")


def test_plan_changed_to_something_else(env):
    got = run(env, f"Plan: {PID}", base={PID: plan_text(PID)},
              head={PID: plan_text(PID, "draft")})
    assert got[0] == "failure" and f"plan {PID} stays draft" in got[1]


def test_plan_not_on_main(env):
    assert run(env, f"Plan: {PID}") == ("failure", f"plan {PID} is not on main")


def test_several_plan_lines_one_failing(env):
    other = "0998-y"
    got = run(env, f"Plan: {other}\nPlan: {PID}",
              base={PID: plan_text(PID), other: plan_text(other, "done")})
    assert got[0] == "failure" and PID in got[1]


def test_partial_for_another_id_does_not_count(env):
    got = run(env, f"Plan: {PID}\nPlan-partial: 0998-y\nRemainder: z",
              base={PID: plan_text(PID)})
    assert got[0] == "failure" and "stays ready" in got[1]


def test_unreadable_file_list_posts_nothing(env, monkeypatch):
    monkeypatch.setattr(env, "list_pull_files", lambda *a, **k: (500, None))
    assert run(env, f"Plan: {PID}", base={PID: plan_text(PID, "done")}) is None


def test_unreadable_contents_posts_nothing(env):
    env.plans[PID] = None            # blob read answers 500
    assert run(env, f"Plan: {PID}", head={PID: None}, files=[f"plans/{PID}.md"]) is None


def test_unreadable_statuses_posts_nothing(env):
    env.statuses_ok = False
    assert run(env, "plain") is None


def test_same_decision_twice_posts_once(env):
    run(env, "plain")
    deps.once()
    assert len(env.sp()) == 1


def test_changed_description_posts_again(env):
    run(env, f"Plan: {PID}", base={PID: plan_text(PID)})
    env.prs[0]["body"] = f"Plan: {PID}\nPlan-partial: {PID}\nRemainder: z"
    deps.once()
    assert len(env.sp()) == 2


def test_implbot_status_neither_suppresses_nor_satisfies(env):
    tfd.pr(env, 1, "plain")
    env.statuses["sha1"] = [{"id": 5, "context": SC, "status": "success",
                             "description": "no Plan: line",
                             "creator": {"login": "implbot"}}]
    deps.once()
    assert len(env.sp()) == 1


def test_wrong_identity_posts_nothing_and_pages_once(env):
    env.login = "implbot"
    tfd.pr(env, 1, "plain")
    assert deps.once() == 2
    assert env.posts == [] and len(env.pages) == 1


def test_base_not_main_is_ignored():
    pr = {"body": f"Plan: {PID}", "base": {"ref": "other"}}
    assert deps.plan_status(pr, [], lambda *a: (None, None)) is None


def test_no_extra_file_list_reads_and_no_get_contents(env, monkeypatch):
    # `decide` (eunomia/deps) reads plans by contents, as it always has; stub
    # it so any `get_contents` call counted here is plan-status's own.
    monkeypatch.setattr(deps, "decide", lambda *a: ("success", "stub"))
    run(env, f"Plan: {PID}", base={PID: plan_text(PID)},
        head={PID: plan_text(PID, "done")})
    # `_tests_markers` and `_changed_plan_files`, once each: as before.
    assert env.list_files_calls == 2
    assert env.contents_calls == 0
    assert env.tree_calls > 0


def test_reads_go_through_tree_lookup_and_blob_text(env, monkeypatch):
    seen = []
    for name in ("_tree_lookup", "_blob_text"):
        orig = getattr(deps, name)
        monkeypatch.setattr(deps, name,
                            lambda *a, _o=orig, _n=name, **k: seen.append(_n) or _o(*a, **k))
    run(env, f"Plan: {PID}", base={PID: plan_text(PID)},
        head={PID: plan_text(PID, "done")})
    assert "_tree_lookup" in seen and "_blob_text" in seen

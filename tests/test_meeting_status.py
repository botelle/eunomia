"""Tests for `eunomia/meeting` in bin/fleet-deps (plan 0145), against a fake forge.

Findings documents are written into a temporary work root and validated by the
real schema; only the forge is replaced.
"""
import importlib.machinery
import importlib.util
import json
import time
from pathlib import Path

import pytest

BIN = Path(__file__).resolve().parent.parent / "bin"


def _load(name, path):
    ldr = importlib.machinery.SourceFileLoader(name, str(path))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, ldr))
    ldr.exec_module(mod)
    return mod


deps = _load("fleet_deps_for_meeting_status", BIN / "fleet-deps")
REPO = "operator/x"
PLAN = "0105-a-thing"
IMPL_HEAD = "a" * 40
LANE_HEAD = "c" * 40
LANE_PR, IMPL_PR = 8, 7
CTX = deps.MEETING_CONTEXT
SLUG = REPO.replace("/", "-")


def lane_pull(number=LANE_PR, sha=LANE_HEAD, user="implbot", plan=PLAN, body=None):
    if body is None:
        body = f"Tests-for: {plan}\nrunner: r\n"
    return {"number": number, "body": body, "user": {"login": user},
            "base": {"ref": "main"},
            "head": {"sha": sha, "ref": f"agent/tests/{plan}/r"}}


def doc(tests=("pass",), outcome="ran", lane_head=LANE_HEAD, impl_head=IMPL_HEAD,
        not_run=(), generated="2026-10-23T00:00:00Z", lanes=True):
    outc = {"pass": "passed", "fail": "failed", "error": "error", "skip": "skipped"}
    lane = {
        "pr": LANE_PR, "head_sha": lane_head, "branch": f"agent/tests/{PLAN}/r", "runner": "r",
        "dispatch_sha": None, "prompt_sha256": None, "prompt_sha256_source": None,
        "prompt_sha256_verified": False, "prompt_sha256_reason": None,
        "prompt_sha256_lane_run": None, "review_id": None, "read_by": "h",
        "read_at": "t", "independent_reader": False, "files": [],
        "run": {"outcome": outcome, "pytest_exit": 0, "duration_s": 1.0, "reason": None},
        "counts": {"pass": 0, "fail": 0, "error": 0, "skip": 0},
        "tests": [{"id": f"t{i}", "outcome": o, "pytest_outcome": outc[o], "reason": None,
                   "reason_redacted": [], "source_path": "tests/lane/a.py", "duration_s": 0.1}
                  for i, o in enumerate(tests)]}
    return {
        "schema": "meeting-findings/1", "repo": REPO, "plan": PLAN, "generated_at": generated,
        "impl": {"pr": IMPL_PR, "head_sha": impl_head},
        "lanes": [lane] if lanes else [],
        "not_run": list(not_run), "comparable": None, "comparability": None,
        "all_passed": False,
        "confinement": {"profile_sha256": "d" * 64,
                        "network": {"outbound": "this-host-only", "bind": "any-local-address",
                                    "denied_ports": [8200]},
                        "env_keys": [], "timeout_seconds": 900},
    }


class FakeForge:
    def __init__(self):
        self.login = "mergebot"
        self.prs = []
        self.files = {}
        self.renamed = {}      # n -> {filename: previous_filename}
        self.impl = {"number": IMPL_PR, "merged": True, "head": {"sha": IMPL_HEAD}}
        self.impl_reads = 0
        self.statuses = {}
        self.posts = []
        self.list_ok = True

    def get_user(self):
        return 200, {"login": self.login}

    def list_pulls(self, repo, state="all", page=1, limit=50, sort=None):
        if not self.list_ok:
            return 500, None
        return 200, (list(self.prs) if page == 1 else [])

    def list_pull_files(self, repo, n, page_cap=20, limit=50):
        renamed = self.renamed.get(n, {})
        return 200, [dict({"filename": f}, **({"previous_filename": renamed[f]}
                                              if f in renamed else {}))
                    for f in self.files.get(n, [])]

    def get_pull(self, repo, n):
        self.impl_reads += 1
        return (200, self.impl) if n == IMPL_PR else (404, None)

    def get_contents(self, repo, path, ref=None):
        return 404, None

    def get_git_tree(self, repo, sha):
        return 404, None

    def get_git_blob(self, repo, sha):
        return 404, None

    def list_statuses(self, repo, sha, page=1, limit=50):
        return 200, (self.statuses.get(sha, []) if page == 1 else [])

    def post_status(self, repo, sha, state, description, context):
        self.posts.append((sha, state, description, context))
        self.statuses.setdefault(sha, []).insert(0, {
            "id": len(self.posts) + 100, "context": context, "status": state,
            "description": description, "creator": {"login": self.login}})
        return 201, {}


@pytest.fixture
def env(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("EUNOMIA_FLEET_DIR", str(tmp_path))
    monkeypatch.setenv("FLEET_WORK_ROOT", str(tmp_path / "work"))
    fake = FakeForge()
    monkeypatch.setattr(deps, "_forge", lambda token: fake)
    monkeypatch.setattr(deps.watch, "_forge", lambda token: fake)
    monkeypatch.setattr(deps, "_token", lambda: ("tok", ""))
    monkeypatch.setattr(deps.watch, "conf_repos", lambda: ([REPO], [REPO]))
    pages = []
    monkeypatch.setattr(deps.watch, "notify",
                        lambda title, body, label=None: pages.append((title, body)) or True)
    fake.tmp, fake.out, fake.pages = tmp_path, capsys, pages
    return fake


def put(env, document, name="aaaaaaaaaaaa"):
    p = env.tmp / "work" / "meetings" / PLAN / name / "findings.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(document))
    return p


def meeting(env, sha=LANE_HEAD):
    got = [p[1:3] for p in env.posts if p[0] == sha and p[3] == CTX]
    return got[-1] if got else None


def run(env):
    assert deps.once() == 0


def test_no_document_posts_nothing(env):
    env.prs = [lane_pull()]
    run(env)
    assert meeting(env) is None


def test_all_pass_is_success(env):
    env.prs = [lane_pull()]
    put(env, doc(("pass", "pass")))
    run(env)
    assert meeting(env) == ("success", "met: 2 passed")


@pytest.mark.parametrize("tests,outcome,want", [
    (("pass", "fail"), "ran", "1 passed, 1 failed"),
    (("error",), "ran", "1 errored"),
    (("pass", "skip"), "ran", "1 skipped"),
    ((), "ran", "no tests recorded"),
    ((), "timeout", "timeout"),
    ((), "refused", "refused"),
    ((), "collection-error", "collection-error"),
])
def test_anything_but_all_pass_is_failure(env, tests, outcome, want):
    env.prs = [lane_pull()]
    put(env, doc(tests, outcome))
    run(env)
    state, desc = meeting(env)
    assert state == "failure" and want in desc


def test_not_run_posts_nothing(env):
    env.prs = [lane_pull()]
    put(env, doc(lanes=False, not_run=[{"pr": LANE_PR, "head_sha": LANE_HEAD, "reason": "unread"}]))
    run(env)
    assert meeting(env) is None


def test_open_implementation_posts_nothing(env):
    env.prs = [lane_pull()]
    env.impl = {"number": IMPL_PR, "merged": False, "head": {"sha": IMPL_HEAD}}
    put(env, doc())
    run(env)
    assert meeting(env) is None


def test_implementation_merged_at_another_head_posts_nothing(env):
    env.prs = [lane_pull()]
    env.impl = {"number": IMPL_PR, "merged": True, "head": {"sha": "e" * 40}}
    put(env, doc())
    run(env)
    assert meeting(env) is None


def test_moved_lane_head_posts_nothing(env):
    new = "f" * 40
    env.prs = [lane_pull(sha=new)]
    put(env, doc())
    run(env)
    assert meeting(env, new) is None


@pytest.mark.parametrize("pull", [
    lane_pull(user="someone-else"),
    lane_pull(body="no header here"),
])
def test_refused_lane_shape_posts_nothing(env, pull):
    env.prs = [pull]
    put(env, doc())
    run(env)
    assert meeting(env) is None


def test_no_tests_marker_is_success(env):
    env.prs = [{"number": 3, "body": "docs", "user": {"login": "x"}, "base": {"ref": "main"},
                "head": {"sha": "9" * 40, "ref": "docs/x"}}]
    env.files[3] = ["docs/a.md"]
    run(env)
    assert meeting(env, "9" * 40) == ("success", deps.NOT_LANE)


def test_changed_file_under_tests_lane_is_a_marker(env):
    # eunomia#1551 and #1631's shape: implbot, a non-lane branch, only
    # tests/lane/ files, no Tests-for and no Plan line — D1's hand-filed
    # tests PR, not a lane.
    env.prs = [{"number": 3, "body": "docs", "user": {"login": "implbot"},
                "base": {"ref": "main"}, "head": {"sha": "9" * 40, "ref": "feat/x"}}]
    env.files[3] = ["tests/lane/test_a.py"]
    run(env)
    assert meeting(env, "9" * 40) == ("success", deps.HAND_FILED)


def test_hand_filed_does_not_apply_to_a_file_outside_the_lane(env):
    env.prs = [{"number": 3, "body": "docs", "user": {"login": "implbot"},
                "base": {"ref": "main"}, "head": {"sha": "9" * 40, "ref": "feat/x"}}]
    env.files[3] = ["tests/lane/test_a.py", "bin/x"]
    run(env)
    assert meeting(env, "9" * 40) is None


def test_hand_filed_does_not_apply_to_a_rename_into_the_lane(env):
    env.prs = [{"number": 3, "body": "docs", "user": {"login": "implbot"},
                "base": {"ref": "main"}, "head": {"sha": "9" * 40, "ref": "feat/x"}}]
    env.files[3] = ["tests/lane/test_a.py"]
    env.renamed = {3: {"tests/lane/test_a.py": "bin/old.py"}}
    run(env)
    assert meeting(env, "9" * 40) is None


def test_hand_filed_does_not_apply_to_an_agent_tests_branch(env):
    env.prs = [{"number": 3, "body": "docs", "user": {"login": "implbot"},
                "base": {"ref": "main"}, "head": {"sha": "9" * 40, "ref": f"agent/tests/{PLAN}/r"}}]
    env.files[3] = ["tests/lane/test_a.py"]
    run(env)
    assert meeting(env, "9" * 40) is None


def test_hand_filed_does_not_apply_to_a_tests_for_line(env):
    env.prs = [{"number": 3, "body": f"Tests-for: {PLAN}\n", "user": {"login": "implbot"},
                "base": {"ref": "main"}, "head": {"sha": "9" * 40, "ref": "feat/x"}}]
    env.files[3] = ["tests/lane/test_a.py"]
    run(env)
    assert meeting(env, "9" * 40) is None


def test_hand_filed_does_not_apply_to_a_plan_line(env):
    env.prs = [{"number": 3, "body": f"Plan: {PLAN}\n", "user": {"login": "implbot"},
                "base": {"ref": "main"}, "head": {"sha": "9" * 40, "ref": "feat/x"}}]
    env.files[3] = ["tests/lane/test_a.py"]
    run(env)
    assert meeting(env, "9" * 40) is None


def test_h1_tests_for_added_at_same_head_is_refused_not_reposted(env):
    """rev2bot's H1 sequence (eunomia#1634): the D1 PR gets D1's `success`; its
    body then gains `Tests-for: <id>` at the same head. `decide_meeting()`
    now returns `None` with `lane refused: ...`, and nothing is posted — a
    status outlives a body edit at the same head, which is exactly why
    fleet-merge's `t5 meeting` (D1b) must not accept this `success`."""
    head = "9" * 40
    pr = {"number": 3, "body": "docs", "user": {"login": "implbot"}, "base": {"ref": "main"},
          "head": {"sha": head, "ref": "feat/x"}}
    env.prs = [pr]
    env.files[3] = ["tests/lane/test_a.py"]
    run(env)
    assert meeting(env, head) == ("success", deps.HAND_FILED)
    pr["body"] = f"Tests-for: {PLAN}\n"
    result, reason, plan = deps.decide_meeting(env, REPO, pr, deps.lib.agent_roles(), {}, {})
    assert result is None and reason.startswith("lane refused:") and plan == PLAN
    posts_before = len(env.posts)
    run(env)
    assert len(env.posts) == posts_before
    assert meeting(env, head) == ("success", deps.HAND_FILED)


def test_unreadable_document_posts_nothing_and_logs_once(env):
    env.prs = [lane_pull()]
    p = put(env, doc())
    p.write_text("{not json")
    env.out.readouterr()
    run(env)
    assert meeting(env) is None
    err = env.out.readouterr().err
    assert err.count("unreadable or invalid") == 1 and str(p) in err


def test_second_pass_posts_nothing(env):
    env.prs = [lane_pull()]
    put(env, doc())
    run(env)
    n = len(env.posts)
    run(env)
    assert len(env.posts) == n


def test_implementation_is_read_once_per_pass(env):
    env.prs = [lane_pull(), lane_pull(number=9, sha="d" * 40)]
    put(env, doc())
    run(env)
    assert env.impl_reads == 1


# ------------------------------------------------------- meeting absence (D2)

def _since_path(env, num=LANE_PR, head=LANE_HEAD, slug=SLUG):
    return env.tmp / "deps-notified" / f"{slug}--{num}--meeting-since-{head[:12]}.pending"


def _sent_path(env, num=LANE_PR, head=LANE_HEAD, slug=SLUG):
    return env.tmp / "deps-notified" / f"{slug}--{num}--meeting-{head[:12]}.pending"


def _seen_path(env, num=LANE_PR, slug=SLUG):
    return env.tmp / "deps-notified" / f"{slug}--{num}--meeting-seen.pending"


def _backdate(path, hours):
    t = float(path.read_text(encoding="utf-8")) - hours * 3600
    path.write_text(str(t), encoding="utf-8")


def corrupt_doc(env):
    """A findings document that exists but fails to parse — a non-waiting
    `None` reason (`findings document unreadable`), useful whenever a test
    only needs *some* non-waiting reason to drive the since/sent markers."""
    p = put(env, doc())
    p.write_text("{not json")
    return p


def test_meeting_absent_pages_once_past_the_threshold(env):
    env.prs = [lane_pull()]
    corrupt_doc(env)
    run(env)
    assert env.pages == []
    since = _since_path(env)
    assert since.exists()
    _backdate(since, 7)
    run(env)
    assert len(env.pages) == 1
    title, body = env.pages[0]
    assert title == "eunomia/meeting absent"
    assert f"{REPO}#{LANE_PR}" in body and "findings document unreadable" in body


def test_meeting_absent_two_passes_already_past_threshold_pages_once(env):
    env.prs = [lane_pull()]
    corrupt_doc(env)
    since = _since_path(env)
    since.parent.mkdir(parents=True, exist_ok=True)
    since.write_text(str(time.time() - 7 * 3600), encoding="utf-8")
    run(env)
    assert len(env.pages) == 1
    run(env)
    assert len(env.pages) == 1


def test_meeting_absent_new_head_pages_again(env):
    env.prs = [lane_pull()]
    corrupt_doc(env)
    run(env)
    _backdate(_since_path(env), 7)
    run(env)
    assert len(env.pages) == 1
    new_head = "d" * 40
    env.prs = [lane_pull(sha=new_head)]
    run(env)
    assert len(env.pages) == 1          # a fresh episode: not yet past threshold
    _backdate(_since_path(env, head=new_head), 7)
    run(env)
    assert len(env.pages) == 2


def test_meeting_absent_then_a_status_clears_both_markers(env):
    env.prs = [lane_pull()]
    p = corrupt_doc(env)
    run(env)
    _backdate(_since_path(env), 7)
    run(env)
    assert len(env.pages) == 1
    since, sent = _since_path(env), _sent_path(env)
    assert since.exists() and sent.exists()
    p.write_text(json.dumps(doc()))
    run(env)
    assert meeting(env) == ("success", "met: 1 passed")
    assert not since.exists() and not sent.exists()


def test_meeting_absent_threshold_zero_disables_paging(env, monkeypatch):
    monkeypatch.setenv("FLEET_DEPS_MEETING_ABSENT_PAGE_H", "0")
    env.prs = [lane_pull()]
    corrupt_doc(env)
    run(env)
    _backdate(_since_path(env), 1000)
    run(env)
    assert env.pages == []


def test_lane_refused_pages_past_threshold(env):
    env.prs = [lane_pull(user="someone-else")]
    put(env, doc())
    run(env)
    assert env.pages == []
    since = _since_path(env)
    assert since.exists()
    _backdate(since, 7)
    run(env)
    assert len(env.pages) == 1
    assert "lane refused" in env.pages[0][1]


def test_tests_marker_without_a_plan_id_pages_past_threshold(env):
    env.prs = [lane_pull(body="Tests-for: \nrunner: r\n")]
    run(env)
    assert env.pages == []
    since = _since_path(env)
    assert since.exists()
    _backdate(since, 7)
    run(env)
    assert len(env.pages) == 1
    assert deps.REASON_NO_PLAN_ID in env.pages[0][1]


def impl_pull(sha="e" * 40, plan=PLAN, body=None):
    body = f"Plan: {plan}\n" if body is None else body
    return {"number": IMPL_PR, "body": body, "user": {"login": "implbot"},
            "base": {"ref": "main"}, "head": {"sha": sha, "ref": "feat/impl"}}


def test_waiting_for_an_open_implementation_never_pages(env):
    env.prs = [lane_pull(), impl_pull()]
    run(env)
    assert env.pages == [] and not _since_path(env).exists()
    run(env)
    assert env.pages == [] and not _since_path(env).exists()


def test_waiting_plan_line_outside_the_bodys_first_block_still_counts(env):
    body = "Some summary text here.\n\nPlan: " + PLAN + "\n"
    env.prs = [lane_pull(), impl_pull(body=body)]
    run(env)
    assert env.pages == [] and not _since_path(env).exists()


def test_waiting_before_the_implementation_pr_opens_never_pages(env):
    env.prs = [lane_pull()]
    run(env)
    assert env.pages == [] and not _since_path(env).exists()
    run(env)
    assert env.pages == [] and not _since_path(env).exists()


def test_seen_marker_then_implementation_leaving_pages_from_that_pass(env):
    env.prs = [lane_pull(), impl_pull()]
    run(env)
    seen = _seen_path(env)
    assert seen.exists()
    assert not _since_path(env).exists()
    env.prs = [lane_pull()]               # the implementation PR leaves the listing
    run(env)
    since = _since_path(env)
    assert since.exists() and env.pages == []
    _backdate(since, 7)
    run(env)
    assert len(env.pages) == 1


def test_seen_marker_survives_a_status_then_pages_at_a_new_head(env):
    env.prs = [lane_pull()]
    put(env, doc())
    run(env)
    assert meeting(env) == ("success", "met: 1 passed")
    seen = _seen_path(env)
    assert seen.exists()
    new_head = "d" * 40
    env.prs = [lane_pull(sha=new_head)]
    run(env)
    assert seen.exists()
    since = _since_path(env, head=new_head)
    assert since.exists() and env.pages == []
    _backdate(since, 7)
    run(env)
    assert len(env.pages) == 1


def test_lane_pr_closing_removes_the_seen_marker(env):
    env.prs = [lane_pull()]
    put(env, doc())
    run(env)
    seen = _seen_path(env)
    assert seen.exists()
    env.prs = []
    run(env)
    assert not seen.exists()


def test_incomplete_listing_sends_no_meeting_page_and_keeps_the_since_marker(env):
    env.prs = [lane_pull()]
    corrupt_doc(env)
    run(env)
    since = _since_path(env)
    _backdate(since, 7)
    env.list_ok = False
    run(env)
    assert all(title != "eunomia/meeting absent" for title, _ in env.pages)
    assert since.exists()
    env.list_ok = True
    run(env)
    assert any(title == "eunomia/meeting absent" for title, _ in env.pages)

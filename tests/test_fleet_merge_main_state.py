"""Tests for bin/fleet-merge's check 11 (plan 0228 D1/D2/D3), against the
fake forge and doubles in tests/test_fleet_merge.py: `main`'s test state,
read from `bin/fleet-watch`'s own record, holds a PR that passed every other
check; the moved-tip race the record can show; and the one page per
repository per episode when the record is unusable, sent only once a PR
actually reaches this check.
"""
import time

import pytest

from test_fleet_merge import (  # noqa: F401
    FakeForge, HEAD, PLAN, REPO, TIP, NEW_TIP, env, findings, merge,
    put_findings, run, tests_pr, write_main_health,
)

MAIN_HEALTH_PATH = lambda tmp_path: tmp_path / "main-health" / "operator__x.json"  # noqa: E731


# -------------------------------------------------------------- green / none
def test_green_record_merges_a_src_pr(env):
    out = run(env)
    assert env.merges == [(7, HEAD)]


def test_green_record_merges_a_tests_pr(env):
    tests_pr(env)
    out = run(env)
    assert env.merges == [(7, HEAD)]


def test_none_record_merges(env):
    write_main_health(env.tmp, state="none", sha=None)
    run(env)
    assert env.merges == [(7, HEAD)]


# ------------------------------------------------------------- red / running
# ------------------------------------------------------------------ / unknown
@pytest.mark.parametrize("state,reason_substr", [
    ("red", "main is red"),
    ("running", "still running"),
    ("unknown", "test state is unknown"),
])
def test_bad_state_blocks_and_reports_check11_no_page(env, state, reason_substr):
    write_main_health(env.tmp, state=state, failing=["CI / tests"] if state == "red" else None)
    out = run(env)
    assert env.merges == []
    assert "11 main state" in out and reason_substr in out
    assert env.pages == []


@pytest.mark.parametrize("state,reason_substr", [
    ("red", "main is red"),
    ("running", "still running"),
    ("unknown", "test state is unknown"),
])
def test_bad_state_blocks_a_tests_pr_too(env, state, reason_substr):
    tests_pr(env)
    write_main_health(env.tmp, state=state, failing=["CI / tests"] if state == "red" else None)
    out = run(env)
    assert env.merges == []
    assert "11 main state" in out and reason_substr in out
    assert env.pages == []


# ------------------------------------------------------------------- moved tip
def test_moved_tip_blocks_no_page(env):
    write_main_health(env.tmp, tip="d" * 40, state="green")
    out = run(env)
    assert env.merges == [] and env.pages == []
    assert "11 main state" in out and "main moved" in out


def test_tip_read_after_other_checks_sees_a_moved_main(tmp_path, monkeypatch, capsys):
    """Check 8's own `get_branch` read is not reused: a fake forge that moves
    `main` between it and check 11's own read is read fresh, and sees the
    move."""
    class MovingMainForge(FakeForge):
        def __init__(self):
            super().__init__()
            self.branch_calls = 0

        def get_branch(self, repo, name):
            self.branch_calls += 1
            tip = TIP if self.branch_calls == 1 else NEW_TIP
            return 200, dict(self.branch, commit={"id": tip})

    monkeypatch.setenv("EUNOMIA_FLEET_DIR", str(tmp_path))
    monkeypatch.setenv("FLEET_WORK_ROOT", str(tmp_path / "work"))
    fake = MovingMainForge()
    monkeypatch.setattr(merge, "_forge", lambda token: fake)
    monkeypatch.setattr(merge, "_token", lambda: ("tok", ""))
    monkeypatch.setattr(merge, "autonomy", lambda repo: "autonomous")
    monkeypatch.setattr(merge.watch, "conf_repos", lambda: ([REPO], [REPO]))
    monkeypatch.setattr(merge.watch, "notify", lambda *a, **k: True)
    put_findings(tmp_path, findings())
    write_main_health(tmp_path)
    assert merge.once() == 0
    out = capsys.readouterr().out
    assert fake.merges == []
    assert "11 main state" in out and "main moved" in out


def test_moved_then_red_logs_twice_a_third_pass_logs_nothing(env):
    write_main_health(env.tmp, tip="d" * 40, state="green")
    out1 = run(env)
    assert "main moved" in out1

    write_main_health(env.tmp, tip=TIP, state="red", sha=TIP, failing=["x"])
    out2 = run(env)
    assert "main is red" in out2

    out3 = run(env)
    assert out3 == ""


def test_review_missing_with_red_main_reports_check6_not_check11(env):
    write_main_health(env.tmp, state="red", failing=["x"])
    env.reviews = env.reviews[:1]
    out = run(env)
    assert env.merges == []
    assert "6 reviews" in out and "11 main state" not in out


def test_protected_path_with_red_main_still_pages_the_owner(env):
    write_main_health(env.tmp, state="red", failing=["x"])
    env.files.append({"filename": "bin/fleet-merge"})
    out = run(env)
    assert env.merges == []
    assert "4 protected paths" in out
    assert len(env.pages) == 1
    title, _body = env.pages[0]
    assert title == "Ready for your merge"


def test_critical_repo_reads_no_record(env, monkeypatch):
    monkeypatch.setattr(merge, "autonomy", lambda repo: "critical")
    called = []
    orig = merge._main_health

    def spy(repo):
        called.append(repo)
        return orig(repo)

    monkeypatch.setattr(merge, "_main_health", spy)
    run(env)
    assert called == []


# -------------------------------------------------------- unusable: D3 pages
def test_no_record_pages_once(env):
    MAIN_HEALTH_PATH(env.tmp).unlink()
    run(env)
    assert env.merges == [] and len(env.pages) == 1
    title, body = env.pages[0]
    assert title == "fleet-merge cannot decide" and "no record" in body


def test_unparseable_record_pages_once(env):
    MAIN_HEALTH_PATH(env.tmp).write_text("{not json")
    run(env)
    assert env.merges == [] and len(env.pages) == 1
    assert "unparseable record" in env.pages[0][1]


def test_stale_record_pages_once(env):
    write_main_health(env.tmp, written_at=time.time() - 11 * 60)
    run(env)
    assert env.merges == [] and len(env.pages) == 1
    assert "11 minutes old" in env.pages[0][1]


def test_nan_written_at_fails_closed(env):
    """A NaN `written_at` never satisfies `age > MAX_AGE`, so without the
    explicit finite check it would read as fresh and merge."""
    write_main_health(env.tmp, written_at=float("nan"))
    run(env)
    assert env.merges == [] and len(env.pages) == 1
    assert "unparseable record" in env.pages[0][1]


def test_future_written_at_fails_closed(env):
    """A `written_at` in the future makes `age` negative, which also passes
    `age > MAX_AGE` as fresh without an explicit non-negative check."""
    write_main_health(env.tmp, written_at=time.time() + 10 * 60)
    run(env)
    assert env.merges == [] and len(env.pages) == 1
    assert "unparseable record" in env.pages[0][1]


def test_unusable_record_pages_once_across_passes(env):
    MAIN_HEALTH_PATH(env.tmp).unlink()
    run(env)
    assert len(env.pages) == 1
    run(env)
    assert len(env.pages) == 1


def test_page_fires_only_once_a_pr_reaches_the_check(env):
    """D3: the record alone never pages — only a PR actually held at check
    11 by it does."""
    MAIN_HEALTH_PATH(env.tmp).unlink()
    env.pr["mergeable"] = False          # blocked at check 10, never reaches 11
    run(env)
    assert env.merges == [] and env.pages == []


def test_marker_kept_when_no_pr_reaches_the_check(env):
    MAIN_HEALTH_PATH(env.tmp).unlink()
    run(env)                             # the PR reaches check 11: pages once
    assert env.merges == [] and len(env.pages) == 1
    env.pr["mergeable"] = False          # now blocked at check 10, never reaches 11
    run(env)
    assert len(env.pages) == 1           # the record is still unusable: kept
    env.pr["mergeable"] = True           # reaches check 11 again
    run(env)
    assert env.merges == [] and len(env.pages) == 1


def test_marker_cleared_by_a_usable_record_without_a_pr_reaching_the_check(env):
    MAIN_HEALTH_PATH(env.tmp).unlink()
    run(env)                             # the PR reaches check 11: pages once
    assert len(env.pages) == 1
    env.pr["mergeable"] = False          # the PR no longer reaches check 11
    write_main_health(env.tmp)           # usable again, regardless
    run(env)
    assert len(env.pages) == 1
    MAIN_HEALTH_PATH(env.tmp).unlink()   # unusable again: a new episode
    env.pr["mergeable"] = True           # reaches check 11 again
    run(env)
    assert len(env.pages) == 2


def test_marker_survives_an_unrelated_undecidable_read_in_between(env, monkeypatch):
    """A pass whose autonomy read fails undecidably calls `_clear_stale`
    before it would reach the per-repository main-health read. That must not
    wipe a `--mainstate` marker already pending from an earlier pass: the
    record is still unusable, so the next pass that reaches check 11 again
    must not page a second time in the same episode."""
    MAIN_HEALTH_PATH(env.tmp).unlink()
    run(env)                             # the PR reaches check 11: pages once
    assert env.merges == [] and len(env.pages) == 1

    def boom(repo):
        raise merge.Undecidable("cannot read autonomy")
    monkeypatch.setattr(merge, "autonomy", boom)
    run(env)                             # autonomy fails before the mainstate read
    assert len(env.pages) == 2           # a different page: the autonomy one

    monkeypatch.setattr(merge, "autonomy", lambda repo: "autonomous")
    run(env)                             # record is still unusable; same episode
    assert len(env.pages) == 2           # no third page


def test_failed_delivery_leaves_no_marker(env, monkeypatch):
    MAIN_HEALTH_PATH(env.tmp).unlink()
    monkeypatch.setattr(merge.watch, "notify", lambda *a, **k: False)
    run(env)
    assert env.pages == []
    monkeypatch.setattr(merge.watch, "notify",
                        lambda title, body, label=None: env.pages.append((title, body)) or True)
    run(env)
    assert len(env.pages) == 1


# ------------------------------------------------------------ D2: one per pass
class TwoPRForge(FakeForge):
    """A second, independent `src` PR at its own head, beside PR #7 — plan
    0228 D2's one-merge-per-repository-per-pass tests."""

    SECOND_HEAD = "c" * 40

    def __init__(self):
        super().__init__()
        self.pr2 = dict(self.pr, number=8, head={"sha": self.SECOND_HEAD})
        self.files2 = [{"filename": "bin/other"}]
        self.reviews2 = [
            {"id": 1, "user": {"login": "revbot"}, "state": "APPROVED",
             "commit_id": self.SECOND_HEAD},
            {"id": 2, "user": {"login": "rev2bot"}, "state": "APPROVED",
             "commit_id": self.SECOND_HEAD}]

    def list_pulls(self, repo, state="all", page=1, limit=50, sort=None):
        # A merged PR is no longer open, same as the real forge.
        merged = {n for n, _sha in self.merges}
        nums = [n for n in (self.pr["number"], self.pr2["number"]) if n not in merged]
        return 200, ([{"number": n} for n in nums] if page == 1 else [])

    def get_pull(self, repo, n):
        return 200, dict(self.pr2 if n == self.pr2["number"] else self.pr)

    def list_pull_files(self, repo, n, page_cap=20, limit=50):
        return 200, (self.files2 if n == self.pr2["number"] else self.files)

    def list_reviews(self, repo, n, page=1, limit=50):
        if page != 1:
            return 200, []
        return 200, (self.reviews2 if n == self.pr2["number"] else self.reviews)


@pytest.fixture
def env2(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("EUNOMIA_FLEET_DIR", str(tmp_path))
    monkeypatch.setenv("FLEET_WORK_ROOT", str(tmp_path / "work"))
    fake = TwoPRForge()
    pages = []
    monkeypatch.setattr(merge, "_forge", lambda token: fake)
    monkeypatch.setattr(merge, "_token", lambda: ("tok", ""))
    monkeypatch.setattr(merge, "autonomy", lambda repo: "autonomous")
    monkeypatch.setattr(merge.watch, "conf_repos", lambda: ([REPO], [REPO]))
    monkeypatch.setattr(merge.watch, "notify",
                        lambda title, body, label=None: pages.append((title, body)) or True)
    fake.pages = pages
    fake.tmp = tmp_path
    fake.out = capsys
    put_findings(tmp_path, findings())
    put_findings(tmp_path, findings(head=TwoPRForge.SECOND_HEAD, pr=8),
                head=TwoPRForge.SECOND_HEAD)
    write_main_health(tmp_path)
    return fake


def test_two_prs_one_merges_other_reports_main_moved(env2):
    out = run(env2)
    assert env2.merges == [(7, HEAD)]
    assert "operator/x#8" in out and "11 main state" in out and "main moved" in out


def test_after_the_record_catches_up_the_next_pass_merges_the_second(env2):
    run(env2)
    assert env2.merges == [(7, HEAD)]
    write_main_health(env2.tmp, tip=env2.next_tip, state="green")
    run(env2)
    assert env2.merges == [(7, HEAD), (8, TwoPRForge.SECOND_HEAD)]


def test_unusable_record_pages_once_across_two_prs_and_passes(env2):
    MAIN_HEALTH_PATH(env2.tmp).unlink()
    run(env2)
    assert env2.merges == [] and len(env2.pages) == 1
    run(env2)
    assert len(env2.pages) == 1


# --------------------------------------------- a record with a null `tip`
def test_null_tip_blocks_as_unknown_not_moved(env):
    """`fleet-watch`'s own branch read can fail, writing a record with
    `tip: null` and `state: "unknown"` — that is not evidence `main` moved,
    so it reports as `unknown`."""
    write_main_health(env.tmp, tip=None, state="unknown", sha=None)
    out = run(env)
    assert env.merges == [] and env.pages == []
    assert "11 main state" in out and "test state is unknown" in out
    assert "main moved" not in out

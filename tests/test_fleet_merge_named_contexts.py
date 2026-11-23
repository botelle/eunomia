"""Tests for check 8's named-contexts rule (plan 0233 D1), against a real
`fleet-config` database — `tests/test_fleet_merge.py`'s doubles and `env`
fixture stand in for the forge, exactly as they do there; only
`main_tests_contexts` is read through the real `fleet-config` subprocess,
because that is the one thing under test.
"""
import types
from pathlib import Path

from test_fleet_merge import (  # noqa: F401  (env, blocked, run, tests_pr: fixtures/helpers)
    FakeForge, HEAD, PLAN, REPO, blocked, env, merge, run, tests_pr,
)

INTAKEAPP_PREFIXES = ("CI / core-ios", "CI / ios-app", "CI / mac-tests")


def _db():
    return merge._fleet_config_db()


def _touch_db():
    """A `fleet.db` that exists, with its schema, but holds no row for
    `main_tests_contexts` — the real-subprocess equivalent of "no row"."""
    db = _db()
    Path(db).parent.mkdir(parents=True, exist_ok=True)
    merge.fleetconfig.connect(db).close()


def _set_contexts(value, repo=REPO):
    db = _db()
    Path(db).parent.mkdir(parents=True, exist_ok=True)
    con = merge.fleetconfig.connect(db)
    try:
        merge.fleetconfig.set_repo_value(con, "main_tests_contexts", repo, value)
    finally:
        con.close()


def _switched_branch(env):
    env.branch["status_check_contexts"] = ["eunomia/deps", "eunomia/meeting"]
    env.statuses.append({"id": 10, "context": "eunomia/meeting", "status": "success",
                         "creator": {"login": "mergebot"}, "description": "met: 1 passed"})


# ------------------------------------------------- D1: intakebot-shaped, one prefix
def test_named_context_success_merges(env):
    _switched_branch(env)
    _set_contexts("CI / tests")
    run(env)
    assert env.merges == [(7, HEAD)]


def test_named_context_failure_refuses(env):
    _switched_branch(env)
    _set_contexts("CI / tests")
    env.statuses[1] = dict(env.statuses[1], status="failure")
    out = run(env)
    assert env.merges == [] and "8 ci" in out and "CI / tests" in out, out


def test_named_context_pending_refuses(env):
    _switched_branch(env)
    _set_contexts("CI / tests")
    env.statuses[1] = dict(env.statuses[1], status="pending")
    blocked(env, "8 ci")


def test_named_context_missing_refuses(env):
    _switched_branch(env)
    _set_contexts("CI / tests")
    env.statuses.pop(1)
    out = run(env)
    assert env.merges == [] and "no context for CI / tests" in out, out


def test_named_context_cancelled_refuses(env):
    _switched_branch(env)
    _set_contexts("CI / tests")
    env.statuses[1] = dict(env.statuses[1], status="failure",
                           description="Has been cancelled")
    blocked(env, "8 ci")


# ----------------------------------------- D1: the row applies to src, not lanes
def test_lane_with_named_row_and_no_ci_context_merges(env):
    tests_pr(env)
    _switched_branch(env)
    _set_contexts("CI / tests")   # no "CI / tests" status anywhere on the lane head
    run(env)
    assert env.merges == [(7, HEAD)]


def test_lane_with_meeting_failure_refuses(env):
    tests_pr(env)
    _switched_branch(env)
    _set_contexts("CI / tests")
    env.statuses = [s for s in env.statuses if s["context"] != "eunomia/meeting"]
    env.statuses.append({"id": 11, "context": "eunomia/meeting", "status": "failure",
                         "creator": {"login": "mergebot"}})
    blocked(env, "t5 meeting")


# --------------------------------- D1: main requiring only eunomia/deps is unchanged
def test_src_main_requires_only_deps_refuses_despite_the_row(env):
    env.branch["status_check_contexts"] = ["eunomia/deps"]
    _set_contexts("CI / tests")
    out = run(env)
    assert (env.merges == []
            and "main requires no CI context besides eunomia/deps" in out), out


def test_lane_main_requires_only_deps_refuses_despite_the_row(env):
    tests_pr(env)
    env.branch["status_check_contexts"] = []
    env.statuses = [s for s in env.statuses if s["context"] != "eunomia/deps"]
    _set_contexts("CI / tests")
    blocked(env, "8 ci")


# ------------------------------------------------- D1: intakeapp-shaped, 3 prefixes
def test_intakeapp_shaped_one_missing_prefix_names_it(env):
    _switched_branch(env)
    _set_contexts("|".join(INTAKEAPP_PREFIXES))
    env.statuses[1] = dict(env.statuses[1], context="CI / core-ios (push)")
    env.statuses.append({"id": 12, "context": "CI / ios-app (push)", "status": "success",
                         "creator": {"login": "ci"}})
    # No status at all for "CI / mac-tests".
    out = run(env)
    assert env.merges == [] and "no context for CI / mac-tests" in out, out


def test_intakeapp_shaped_all_three_prefixes_merges(env):
    _switched_branch(env)
    _set_contexts("|".join(INTAKEAPP_PREFIXES))
    env.statuses[1] = dict(env.statuses[1], context="CI / core-ios (push)")
    env.statuses.append({"id": 12, "context": "CI / ios-app (push)", "status": "success",
                         "creator": {"login": "ci"}})
    env.statuses.append({"id": 13, "context": "CI / mac-tests (push)", "status": "success",
                         "creator": {"login": "ci"}})
    run(env)
    assert env.merges == [(7, HEAD)]


# ----------------------------------------------------- D1: no row, through the CLI
def test_no_row_happy_path_merges(env):
    _touch_db()
    run(env)
    assert env.merges == [(7, HEAD)]


def test_no_row_pending_and_missing_ci(env):
    _touch_db()
    env.statuses[1] = dict(env.statuses[1], status="pending")
    blocked(env, "8 ci")
    env.statuses.pop(1)
    blocked(env, "8 ci")


def test_no_row_failing_other_required_context(env):
    _touch_db()
    env.branch["status_check_contexts"].append("Lint")
    blocked(env, "8 ci")


# ----------------------------------------------- D1: an unreadable fleet-config read
def test_fleet_config_nonzero_exit_is_undecidable(env, monkeypatch):
    _touch_db()
    monkeypatch.setattr(
        merge.subprocess, "run",
        lambda *a, **k: types.SimpleNamespace(returncode=1, stdout="", stderr="boom"))
    run(env)
    assert env.merges == [] and len(env.pages) == 1


def test_fleet_config_unparseable_output_is_undecidable(env, monkeypatch):
    _touch_db()
    monkeypatch.setattr(
        merge.subprocess, "run",
        lambda *a, **k: types.SimpleNamespace(returncode=0, stdout="not json", stderr=""))
    run(env)
    assert env.merges == [] and len(env.pages) == 1


def test_no_database_at_all_is_treated_as_no_row(env):
    # The `env` fixture never creates a `fleet.db`: the default case for
    # every test above this point already covers it, but assert it plainly.
    assert not Path(_db()).exists()
    run(env)
    assert env.merges == [(7, HEAD)]

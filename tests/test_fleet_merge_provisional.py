"""Tests for bin/fleet-merge's check 11 reading `provisional` (plan 0230 D2),
against the fake forge and doubles in tests/test_fleet_merge.py: a `green`
main-health record that `fleet-watch` marked provisional holds a PR exactly
as `red` or `running` would, with its own reason and no page.
"""
import json
import time

import pytest

from test_fleet_merge import (  # noqa: F401
    FakeForge, HEAD, PLAN, REPO, TIP, env, findings, merge, put_findings,
    run,
)


def write_provisional(tmp_path, repo=REPO, tip=TIP, state="green", sha=None,
                      failing=None, provisional=None, written_at=None):
    """Like `test_fleet_merge.write_main_health`, with an optional
    `provisional` field — omitted entirely when `provisional` is `None`, so a
    record from before plan 0230 can be written too."""
    path = tmp_path / "main-health" / (repo.replace("/", "__") + ".json")
    path.parent.mkdir(parents=True, exist_ok=True)
    rec = {"tip": tip, "state": state, "sha": tip if sha is None else sha,
          "failing": failing or [],
          "written_at": time.time() if written_at is None else written_at}
    if provisional is not None:
        rec["provisional"] = provisional
    path.write_text(json.dumps(rec))


def test_provisional_green_blocks_reports_check11_and_pages_nothing(env):
    write_provisional(env.tmp, provisional=True)
    out = run(env)
    assert env.merges == []
    assert "11 main state" in out and "provisional" in out
    assert env.pages == []


@pytest.mark.parametrize("provisional", [False, None])
def test_non_provisional_or_missing_field_green_merges(env, provisional):
    write_provisional(env.tmp, provisional=provisional)
    run(env)
    assert env.merges == [(7, HEAD)]


@pytest.mark.parametrize("state,reason_substr", [
    ("red", "main is red"),
    ("running", "still running"),
    ("unknown", "test state is unknown"),
])
def test_other_states_report_their_own_reason_regardless_of_provisional(
        env, state, reason_substr):
    write_provisional(env.tmp, state=state,
                      failing=["CI / tests"] if state == "red" else None,
                      provisional=True)
    out = run(env)
    assert env.merges == []
    assert "11 main state" in out and reason_substr in out
    assert env.pages == []


def test_held_first_as_provisional_then_by_running_logs_two_lines(env):
    write_provisional(env.tmp, provisional=True)
    out1 = run(env)
    assert env.merges == [] and "provisional" in out1

    write_provisional(env.tmp, state="running", provisional=True)
    out2 = run(env)
    assert env.merges == [] and "still running" in out2

    out3 = run(env)                      # same head, same kind: logged once
    assert out3 == ""

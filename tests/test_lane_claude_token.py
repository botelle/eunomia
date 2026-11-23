"""Tests for plan 0244: `fleet-lane`'s `sub-opus` tester spends the fleet's
own Claude token (`bin/orchestrator`'s `claude_token()`, exactly as plan 0116
wired the implementer and plan 0219 wired the triage seat) instead of relying
on a stored `/login` on the host.

Reuses tests/test_fleet_lane.py's module loader, fixture repo and fakes, the
way test_followups_claude_token.py reuses test_fleet_followups.py's: no test
here touches the vault or holds a real token.
"""
import json
import sys

import pytest

from test_fleet_lane import (  # noqa: F401  (helpers reused by name)
    mod, REPO, PLAN_ID, DEFAULT_CAP,
    _build_target_repo, _run, _load_orch, _fake_claude, _good_claude_stdout,
    _write_fake_antigravity, _fake_antigravity_runner,
    _lane, _rows, _spawns, _log_text, _Pages,
)

STUB_TOKEN = "stub-claude-oauth-SECRETVALUE-0123456789"

_FAKE_CLAUDE_CAPTURE_ENV = '''\
#!{py}
import json, os, sys
sys.stdin.read()
with open({capture!r}, "w") as f:
    json.dump(dict(os.environ), f)
doc = {{"files": [{{"path": "tests/lane/test_generated.py",
                   "content": "def test_x():\\n    pass\\n"}}],
       "gaps": [], "notes": "fake claude"}}
print(json.dumps({{"result": json.dumps(doc), "usage": {{"output_tokens": 1}}}}))
'''


@pytest.fixture
def helper(monkeypatch):
    """A stub `FLEET_CLAUDE_TOKEN_CMD` printing `STUB_TOKEN`; a test that wants
    a different one calls this again with its own body."""
    def write(body=f"echo {STUB_TOKEN}"):
        monkeypatch.setenv("FLEET_CLAUDE_TOKEN_CMD", body)
    write()
    return write


def _fake_claude_capturing_env(tmp_path, monkeypatch):
    """A `claude` on PATH that writes its whole environment to
    `tmp_path/env_capture.json` and otherwise answers like `_good_claude_stdout`."""
    capture = tmp_path / "env_capture.json"
    bindir = tmp_path / "fakebin-capture"
    bindir.mkdir(exist_ok=True)
    fake = bindir / "claude"
    fake.write_text(_FAKE_CLAUDE_CAPTURE_ENV.format(py=sys.executable, capture=str(capture)))
    fake.chmod(0o755)
    import os
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")
    return capture


# --------------------------------------------------------------- D1 the spend
def test_sub_opus_gets_the_token_in_env_and_no_api_key(tmp_path, monkeypatch, helper):
    sha, _ = _build_target_repo(tmp_path)
    capture = _fake_claude_capturing_env(tmp_path, monkeypatch)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-must-not-be-passed")

    rc, _ = _run(tmp_path, REPO, PLAN_ID, sha, "sub-opus", _load_orch())

    assert rc == 0
    env_seen = json.loads(capture.read_text())
    assert env_seen.get("CLAUDE_CODE_OAUTH_TOKEN") == STUB_TOKEN
    assert "ANTHROPIC_API_KEY" not in env_seen


def test_sub_antigravity_gets_no_claude_token(tmp_path, helper):
    sha, _ = _build_target_repo(tmp_path)
    orch = _load_orch()
    orch.RUNNERS = dict(orch.RUNNERS)
    orch.RUNNERS["sub-antigravity"] = _fake_antigravity_runner(
        orch, _write_fake_antigravity(tmp_path))

    rc, _ = _run(tmp_path, REPO, PLAN_ID, sha, "sub-antigravity", orch)

    assert rc == 0
    lane_dir = mod.lib.work_root() / "lanes" / PLAN_ID / "sub-antigravity"
    env_seen = json.loads((lane_dir / "cwd" / "env_capture.json").read_text())
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in env_seen


# ------------------------------------------------- D2 a missing token refuses
@pytest.mark.parametrize("helper_body", ["exit 1", "true"])
def test_a_broken_helper_refuses_before_any_spawn_cap_or_row(
        tmp_path, monkeypatch, helper_body):
    sha, _ = _build_target_repo(tmp_path)
    counter = _fake_claude(tmp_path, monkeypatch, _good_claude_stdout())
    # _fake_claude's own stub FLEET_CLAUDE_TOKEN_CMD is overridden to fail
    monkeypatch.setenv("FLEET_CLAUDE_TOKEN_CMD", helper_body)

    rc, pages = _lane(tmp_path, sha)

    assert rc == 1
    assert _spawns(counter) == 0, "claude must never be spawned without the token"
    (row,) = _rows(tmp_path)
    assert (row["outcome"], row["spawned"]) == ("refused", 0)
    assert "implementer credential rejected" in row["detail"]
    assert "FLEET_CLAUDE_TOKEN_CMD" in row["detail"]
    assert pages and "refused" in pages[0][0]


def test_a_missing_helper_also_refuses_before_any_spawn(tmp_path, monkeypatch):
    sha, _ = _build_target_repo(tmp_path)
    counter = _fake_claude(tmp_path, monkeypatch, _good_claude_stdout())
    monkeypatch.setenv("FLEET_CLAUDE_TOKEN_CMD", "/no/such/helper-0244")

    rc, _ = _lane(tmp_path, sha)

    assert rc == 1
    assert _spawns(counter) == 0
    (row,) = _rows(tmp_path)
    assert (row["outcome"], row["spawned"]) == ("refused", 0)


# ----------------------------------------- the value reaches no file or page
def test_the_token_value_appears_in_no_file_the_lane_writes_or_any_page(
        tmp_path, monkeypatch, helper):
    sha, _ = _build_target_repo(tmp_path)
    _fake_claude(tmp_path, monkeypatch, _good_claude_stdout())
    orch = _load_orch()
    pages = _Pages(orch)

    rc, _ = _run(tmp_path, REPO, PLAN_ID, sha, "sub-opus", orch)

    assert rc == 0
    lane_dir = mod.lib.work_root() / "lanes" / PLAN_ID / "sub-opus"
    for p in lane_dir.rglob("*"):
        if p.is_file():
            assert STUB_TOKEN not in p.read_text(errors="replace"), p
    assert STUB_TOKEN not in _log_text(runner="sub-opus")
    assert all(STUB_TOKEN not in title and STUB_TOKEN not in body
               for title, body in pages.pages)

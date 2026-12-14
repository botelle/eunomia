"""plan 0271 D2: fleet-collect's `_redact` uses the governed conf list, then its own
`_SECRETISH` shapes, and `fleet-sessions list --json` prints a redacted `wrap_up` ask."""
import importlib.machinery
import importlib.util
import json
import re
from pathlib import Path

import pytest

BIN = Path(__file__).resolve().parent.parent / "bin"
AKIA = "AKIA" + "ABCDEFGHIJKLMNOP"
PEM = "-----BEGIN " + "RSA PRIVATE KEY-----"
BAO = "hvs." + "A" * 24                     # exists only as a conf `content` row


def _load(name, modname):
    loader = importlib.machinery.SourceFileLoader(modname, str(BIN / name))
    spec = importlib.util.spec_from_loader(modname, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


@pytest.fixture
def fc():
    return _load("fleet-collect", "fleet_collect_governed")


@pytest.mark.parametrize("secret", [AKIA, PEM, BAO])
def test_conf_shapes_are_redacted(fc, secret):
    out = fc._redact(f"please use {secret} for this")
    assert secret not in out
    assert "[redacted]" in out


def test_a_shape_from_a_test_conf_row_is_redacted(fc, monkeypatch):
    # the list is the conf's: a new `content` row needs no edit to fleet-collect
    monkeypatch.setattr(fc, "_GOVERNED", [("zz", re.compile(r"zz-[0-9]{6}"))])
    assert fc._redact("code zz-123456 ok") == "code [redacted] ok"


@pytest.mark.parametrize("secret", [
    "ghp_" + "a" * 20,
    "xoxb-" + "1" * 12,
    "sk-" + "a" * 20,
    "eyJ" + "a" * 12 + "." + "b" * 12 + "." + "c" * 6,
    "password: hunter2hunter2",
    "api_key=abcd1234",
    "0123456789abcdef" * 3,                 # 48 hex: a PAT's shape
    "a" * 40,
])
def test_every_earlier_secretish_shape_is_still_redacted(fc, secret):
    out = fc._redact(f"x {secret} y")
    assert out != f"x {secret} y"
    assert "[redacted]" in out


def test_marker_and_plain_text_are_unchanged(fc):
    assert fc._redact("nothing to see") == "nothing to see"


def test_fleet_sessions_list_json_redacts_an_akia_key_in_the_ask(tmp_path, monkeypatch, capsys):
    fs = _load("fleet-sessions", "fleet_sessions_governed")
    for k in ("FLEET_DB", "FLEET_FORGEJO_URL", "FLEET_SESSIONS_PR_CACHE", "FLEET_CI_TOKEN_CMD"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("FLEET_REVIEWER_TRANSCRIPTS", str(tmp_path / "no-reviewer-root"))
    projects = tmp_path / "projects"
    monkeypatch.setattr(fs, "PROJECTS", projects)
    p = projects / "-Users-x-dev-eunomia" / "22222222-2222-4222-8222-222222222222.jsonl"
    p.parent.mkdir(parents=True)
    recs = [
        {"type": "user", "message": {"content": "go"}},
        {"type": "assistant", "message": {"stop_reason": "tool_use", "content": [
            {"type": "tool_use", "name": "mcp__ccd_turn__wrap_up",
             "input": {"ask": f"Rotate {AKIA}?"}}]}},
        {"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": "ok"}]}},
        {"type": "assistant", "message": {"stop_reason": "end_turn", "content": [
            {"type": "text", "text": "waiting"}]}},
    ]
    p.write_text("".join(json.dumps(r) + "\n" for r in recs))
    rc = fs.main(["--db", str(tmp_path / "fleet.db"), "list", "--json",
                  "--pr-cache", str(tmp_path / "pr-cache.json")])
    assert rc == 0
    out = capsys.readouterr().out
    assert AKIA not in out
    assert "Rotate [redacted]?" in out

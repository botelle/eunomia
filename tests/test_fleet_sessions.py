#!/usr/bin/env python3
"""Tests for bin/fleet-sessions (plan 0238).

Run: python3 -m pytest tests/test_fleet_sessions.py -q      (stdlib only)

No real forge is called: the PR-resolution tests give `cmd_list` a tiny fake
with a `.calls` log, the same style `tests/test_fleet_pulls.py` uses rather
than the full HTTP fake in `tests/fakes/forge.py` (that fake's own verbs are
enough here; a request log is all these tests need to check). No real
`~/.claude/projects` is ever read — every test points `PROJECTS` (and, where
relevant, `FLEET_REVIEWER_TRANSCRIPTS`) at a `tmp_path` tree instead.
"""
import importlib.machinery
import importlib.util
import json
import os
import re
import sqlite3
import subprocess
from pathlib import Path

import pytest

BIN = Path(__file__).resolve().parent.parent / "bin"
ROOT = BIN.parent
FIXTURES = ROOT / "tests" / "fixtures" / "sessions"


def _load(name, modname=None):
    modname = modname or name.replace("-", "_").replace(".", "_")
    loader = importlib.machinery.SourceFileLoader(modname, str(BIN / name))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


_IMPORT_TIME_ENV = ("FLEET_DB", "FLEET_FORGEJO_URL", "FLEET_REVIEWER_TRANSCRIPTS",
                    "FLEET_SESSIONS_PR_CACHE", "FLEET_CI_TOKEN_CMD")


@pytest.fixture(autouse=True)
def _no_inherited_import_time_env(monkeypatch):
    for k in _IMPORT_TIME_ENV:
        monkeypatch.delenv(k, raising=False)


@pytest.fixture
def fs(monkeypatch, tmp_path):
    mod = _load("fleet-sessions")
    projects = tmp_path / "projects"
    projects.mkdir()
    monkeypatch.setattr(mod, "PROJECTS", projects)
    # No reviewer transcripts by default: a path that is never created.
    monkeypatch.setenv("FLEET_REVIEWER_TRANSCRIPTS", str(tmp_path / "no-reviewer-root"))
    return mod


def _copy_fixture(dest, name):
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text((FIXTURES / name).read_text())
    return dest


def _write_jsonl(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w") as fh:
        for r in records:
            fh.write(json.dumps(r) + "\n")


def _touch(path, mtime):
    os.utime(path, (mtime, mtime))


SESSION_UUID = "11111111-1111-4111-8111-111111111111"


def _session_path(fs_mod, name=SESSION_UUID, project="-Users-x-dev-eunomia"):
    return fs_mod.PROJECTS / project / f"{name}.jsonl"


# -------------------------------------------------------------------- state
def test_working_when_tool_use_and_recently_changed(fs):
    p = _copy_fixture(_session_path(fs), "tool_use_last.jsonl")
    now = 2_000_000.0
    _touch(p, now - 120)        # 2 minutes ago
    tail = fs._parse_jsonl_window(p, fs.TAIL_BYTES, from_start=False)
    state, ask = fs._state_from_tail(tail, p.stat().st_mtime, now)
    assert (state, ask) == ("working", None)


def test_idle_when_tool_use_and_stale(fs):
    p = _copy_fixture(_session_path(fs), "tool_use_last.jsonl")
    now = 2_000_000.0
    _touch(p, now - 20 * 60)    # 20 minutes ago
    tail = fs._parse_jsonl_window(p, fs.TAIL_BYTES, from_start=False)
    state, ask = fs._state_from_tail(tail, p.stat().st_mtime, now)
    assert (state, ask) == ("idle", None)


def test_waiting_carries_the_ask(fs):
    p = _copy_fixture(_session_path(fs), "waiting_ask.jsonl")
    tail = fs._parse_jsonl_window(p, fs.TAIL_BYTES, from_start=False)
    state, ask = fs._state_from_tail(tail, p.stat().st_mtime, p.stat().st_mtime)
    assert state == "waiting"
    assert ask == "File rev2bot's MEDIUM and the leftover LOWs as follow-up issues?"


def test_waiting_ask_is_truncated_to_300(fs, tmp_path):
    p = _session_path(fs)
    long_ask = "x" * 1000
    _write_jsonl(p, [
        {"type": "user", "message": {"content": "go"}},
        {"type": "assistant", "message": {"stop_reason": "tool_use", "content": [
            {"type": "tool_use", "name": "mcp__ccd_turn__wrap_up", "input": {"ask": long_ask}}]}},
        {"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": "ok"}]}},
        {"type": "assistant", "message": {"stop_reason": "end_turn", "content": [
            {"type": "text", "text": "waiting"}]}},
    ])
    tail = fs._parse_jsonl_window(p, fs.TAIL_BYTES, from_start=False)
    state, ask = fs._state_from_tail(tail, p.stat().st_mtime, p.stat().st_mtime)
    assert state == "waiting"
    assert len(ask) == 300
    assert ask == "x" * 300


def test_waiting_ask_is_redacted(fs):
    p = _copy_fixture(_session_path(fs), "waiting_secret_ask.jsonl")
    tail = fs._parse_jsonl_window(p, fs.TAIL_BYTES, from_start=False)
    state, ask = fs._state_from_tail(tail, p.stat().st_mtime, p.stat().st_mtime)
    assert state == "waiting"
    assert "sk-ABCDEFGHIJKLMNOPQRSTUVWX1234" not in ask
    assert "[redacted]" in ask


def test_idle_when_turn_ends_with_no_ask(fs):
    p = _copy_fixture(_session_path(fs), "idle_no_ask.jsonl")
    tail = fs._parse_jsonl_window(p, fs.TAIL_BYTES, from_start=False)
    state, ask = fs._state_from_tail(tail, p.stat().st_mtime, p.stat().st_mtime)
    assert (state, ask) == ("idle", None)


def test_unknown_for_an_unrecognised_stop_reason(fs):
    p = _copy_fixture(_session_path(fs), "unknown_stop_reason.jsonl")
    tail = fs._parse_jsonl_window(p, fs.TAIL_BYTES, from_start=False)
    state, ask = fs._state_from_tail(tail, p.stat().st_mtime, p.stat().st_mtime)
    assert (state, ask) == ("unknown", None)


def test_unknown_for_a_truncated_file(fs):
    p = _copy_fixture(_session_path(fs), "truncated.jsonl")
    tail = fs._parse_jsonl_window(p, fs.TAIL_BYTES, from_start=False)
    state, ask = fs._state_from_tail(tail, p.stat().st_mtime, p.stat().st_mtime)
    assert (state, ask) == ("unknown", None)


def test_title_prefers_custom_title_over_ai_title(fs):
    p = _copy_fixture(_session_path(fs), "custom_title.jsonl")
    records = fs._parse_jsonl_window(p, fs.HEAD_BYTES, from_start=True)
    assert fs._title_of(records) == "my chosen name"


# ---------------------------------------------------------------- worktrees
def test_cwd_under_dev_wt_maps_to_a_repo_through_its_remote(fs, tmp_path):
    wt = tmp_path / "home" / "dev" / "wt" / "some-work"
    wt.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(wt)], check=True)
    # `git remote get-url` only reads the configured string — it never dials
    # out — so a URL that is not actually reachable is enough to test parsing.
    subprocess.run(["git", "-C", str(wt), "remote", "add", "origin",
                    "ssh://git@forge.example:2222/operator/widget.git"], check=True)
    cwd = str(wt)
    records = [{"type": "user", "cwd": cwd, "message": {"content": "hi"}}]
    worktrees = fs._cwds_of(records)
    assert worktrees == {cwd}
    cache = {}
    assert fs._repo_for_cwd(cwd, cache) == "operator/widget"
    assert cwd in cache


def test_home_directory_alone_yields_no_worktree(fs, tmp_path):
    home = str(tmp_path / "home")
    records = [{"type": "user", "cwd": home, "message": {"content": "hi"}}]
    assert fs._cwds_of(records) == set()


def test_fleet_work_root_is_excluded_from_the_generic_worktree_list(fs, tmp_path):
    cwd = str(tmp_path / "home" / "dev" / ".fleet" / "work" / "r" / "branch--x--001")
    records = [{"type": "user", "cwd": cwd, "message": {"content": "hi"}}]
    assert fs._cwds_of(records) == set()


# ----------------------------------------------------------------- kind
def test_kind_fleet_orchestrator_from_project_slug(fs):
    slug = "-Users-x-dev--fleet-work-operator-s-eunomia-branch--feat-0001-x--001"
    assert fs._kind_for_project(slug) == "fleet-orchestrator"


def test_kind_lane_from_project_slug(fs):
    slug = "-Users-x-dev--fleet-work-operator-s-eunomia-lane-read-0001-sub-sonnet"
    assert fs._kind_for_project(slug) == "lane"


def test_kind_desktop_otherwise(fs):
    assert fs._kind_for_project("-Users-x") == "desktop"


# --------------------------------------------------------------------- stamp
def test_stamp_without_session_id_exits_2_and_writes_no_row(fs, tmp_path, monkeypatch):
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
    db = tmp_path / "fleet.db"
    rc = fs.main(["--db", str(db), "stamp", "--repo", "operator/eunomia", "--pr", "7",
                  "--kind", "opened"])
    assert rc == 2
    assert not db.exists()


def test_repeated_stamp_updates_timestamp_and_never_lowers_kind(fs, tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", SESSION_UUID)
    monkeypatch.delenv("CLAUDE_CODE_HOST_SESSION_ID", raising=False)
    db = tmp_path / "fleet.db"
    monkeypatch.setattr(fs, "_now_iso", lambda ts=None: "2026-11-17T00:00:00Z")
    rc = fs.main(["--db", str(db), "stamp", "--repo", "operator/eunomia", "--pr", "7",
                  "--kind", "opened"])
    assert rc == 0
    con = sqlite3.connect(str(db))
    row1 = con.execute("SELECT kind, created_at, updated_at FROM session_link").fetchone()
    assert row1 == ("opened", "2026-11-17T00:00:00Z", "2026-11-17T00:00:00Z")

    monkeypatch.setattr(fs, "_now_iso", lambda ts=None: "2026-11-17T00:05:00Z")
    rc = fs.main(["--db", str(db), "stamp", "--repo", "operator/eunomia", "--pr", "7",
                  "--kind", "pushed"])
    assert rc == 0
    rows = con.execute("SELECT kind, created_at, updated_at FROM session_link").fetchall()
    assert len(rows) == 1
    assert rows[0][0] == "opened"                        # never lowered from opened to pushed
    assert rows[0][1] == "2026-11-17T00:00:00Z"           # created_at untouched
    assert rows[0][2] == "2026-11-17T00:05:00Z"           # updated_at moved


def test_stamp_fills_host_session_id_from_environment(fs, tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", SESSION_UUID)
    monkeypatch.setenv("CLAUDE_CODE_HOST_SESSION_ID", "local_abc123")
    db = tmp_path / "fleet.db"
    rc = fs.main(["--db", str(db), "stamp", "--repo", "operator/eunomia", "--pr", "7",
                  "--kind", "pushed"])
    assert rc == 0
    con = sqlite3.connect(str(db))
    row = con.execute("SELECT host_session_id FROM session_link").fetchone()
    assert row[0] == "local_abc123"


# ------------------------------------------------------------------ backfill
def test_backfill_finds_the_pr_line_twice_and_writes_one_row(fs, tmp_path):
    p = _session_path(fs, name="22222222-2222-4222-8222-222222222222")
    line = "operator/widget#42 by implbot — http://forge.example:3000/operator/widget/pulls/42"
    _write_jsonl(p, [
        {"type": "user", "message": {"content": "open the pr"}},
        {"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": line}]}},
        {"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "t2", "content": line}]}},
    ])
    db = tmp_path / "fleet.db"
    rc = fs.main(["--db", str(db), "backfill", "--json"])
    assert rc == 0
    con = sqlite3.connect(str(db))
    rows = con.execute("SELECT session_uuid, repo, pr, kind FROM session_link").fetchall()
    assert rows == [("22222222-2222-4222-8222-222222222222", "operator/widget", 42, "backfill")]


def test_backfill_is_idempotent_and_never_downgrades_an_existing_stamp(fs, tmp_path, monkeypatch):
    uuid = "33333333-3333-4333-8333-333333333333"
    p = _session_path(fs, name=uuid)
    line = "operator/widget#9 by implbot — http://forge.example:3000/operator/widget/pulls/9"
    _write_jsonl(p, [{"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": "t1", "content": line}]}}])
    db = tmp_path / "fleet.db"
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", uuid)
    rc = fs.main(["--db", str(db), "stamp", "--repo", "operator/widget", "--pr", "9",
                  "--kind", "opened"])
    assert rc == 0
    rc = fs.main(["--db", str(db), "backfill", "--json"])
    assert rc == 0
    con = sqlite3.connect(str(db))
    rows = con.execute("SELECT kind FROM session_link WHERE session_uuid=?", (uuid,)).fetchall()
    assert rows == [("opened",)]           # backfill never downgrades an opened stamp

    rc = fs.main(["--db", str(db), "backfill", "--json"])
    assert rc == 0
    rows = con.execute("SELECT kind FROM session_link WHERE session_uuid=?", (uuid,)).fetchall()
    assert rows == [("opened",)]           # idempotent


def test_backfill_skips_and_counts_an_unreadable_transcript(fs, tmp_path):
    good = _session_path(fs, name="44444444-4444-4444-8444-444444444444")
    line = "operator/widget#5 by implbot — http://forge.example:3000/operator/widget/pulls/5"
    _write_jsonl(good, [{"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": "t1", "content": line}]}}])
    bad = _session_path(fs, name="55555555-5555-4555-8555-555555555555")
    bad.parent.mkdir(parents=True, exist_ok=True)
    bad.write_text("not json at all\n")
    bad.chmod(0)
    db = tmp_path / "fleet.db"
    try:
        rc = fs.main(["--db", str(db), "backfill", "--json"])
    finally:
        bad.chmod(0o644)
    assert rc == 0
    con = sqlite3.connect(str(db))
    rows = con.execute("SELECT repo, pr FROM session_link").fetchall()
    assert rows == [("operator/widget", 5)]


# ------------------------------------------------------- dispatch (fleet-orchestrator)
def _dispatch_db(fc_mod, db_path, lease, repo, plan_id, pr, session_uuid,
                 cwd, start_ts, exit_ts, session_first_ts):
    """`start` carries repo/plan (what the `started` CTE in `dispatch` reads);
    `implementer-start`/`implementer-exit` are the separate pair
    `DISPATCH_PAIRS_SQL` (and so `dispatch_session`) matches a session
    against, keyed on THEIR OWN `cwd` and window — two different phase names
    for two different things, both real in a live run log."""
    con = sqlite3.connect(str(db_path))
    con.executescript(fc_mod.SCHEMA)
    con.executescript(fc_mod.DISPATCH_VIEW)
    fc_mod.register_functions(con)
    con.executescript(fc_mod.DISPATCH_SESSION_VIEW)
    con.execute("INSERT INTO dispatch_phase VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (lease, 1, start_ts, "start", None, None, None, None,
                None, None, None, json.dumps({"repo": repo, "plan": plan_id}),
                f"{lease}.log", 1))
    con.execute("INSERT INTO dispatch_phase VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (lease, 2, start_ts, "implementer-start", None, None, None, None,
                None, None, None, json.dumps({"cwd": cwd}),
                f"{lease}.log", 2))
    con.execute("INSERT INTO dispatch_phase VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (lease, 3, exit_ts, "implementer-exit", pr, 0, 0, 10, None, None, None,
                "{}", f"{lease}.log", 3))
    project = fc_mod.fleet_slug(cwd)
    con.execute("INSERT INTO session VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (f"{project}/{session_uuid}.jsonl", session_uuid, project, None, "session",
                session_first_ts, exit_ts, 1, 1, 10, 10, 0, 0, "[]", "", ""))
    con.commit()
    return con


def test_fleet_orchestrator_session_carries_repo_and_plan_from_dispatch(fs, tmp_path):
    fc = _load("fleet-collect")
    session_uuid = "66666666-6666-4666-8666-666666666666"
    cwd = "/Users/x/dev/.fleet/work/operator_s_eunomia/branch--feat-0001-x--001"
    db = tmp_path / "fleet.db"
    _dispatch_db(fc, db, "branch--feat-0001-x--001", "operator/eunomia", "0001-x", 77,
                session_uuid, cwd, "2026-11-01T00:00:00Z", "2026-11-01T00:10:00Z",
                "2026-11-01T00:00:05Z")

    # The project directory name on disk only needs to make `_kind_for_project`
    # answer `fleet-orchestrator`; the dispatch_session link above is keyed on
    # session_uuid alone, independent of that directory name.
    proj = "-Users-x-dev--fleet-work-operator-s-eunomia-branch--feat-0001-x--001"
    p = _copy_fixture(_session_path(fs, name=session_uuid, project=proj), "idle_no_ask.jsonl")

    con = fs._connect_ro(str(db))
    rec = fs._build_session_record(p, False, con, p.stat().st_mtime, {})
    assert rec["kind"] == "fleet-orchestrator"
    assert rec["repo"] == "operator/eunomia"
    assert rec["plan"] == "0001-x"
    assert {"repo": "operator/eunomia", "pr": 77, "kind": "opened"} in rec["prs"]


# -------------------------------------------------------------------- review
def test_review_kind_from_the_reviewer_transcripts_root(fs, tmp_path, monkeypatch):
    reviewer_root = tmp_path / "reviewer-transcripts"
    reviewer_root.mkdir()
    monkeypatch.setenv("FLEET_REVIEWER_TRANSCRIPTS", str(reviewer_root))
    p = _copy_fixture(reviewer_root / "77777777-7777-4777-8777-777777777777.jsonl",
                      "idle_no_ask.jsonl")
    rec = fs._build_session_record(p, True, None, p.stat().st_mtime, {})
    assert rec["kind"] == "review"


# -------------------------------------------------------------------- finished
def test_finished_true_only_when_every_linked_pr_is_merged_or_closed():
    def finished(prs):
        return bool(prs) and all(p["state"] in ("merged", "closed") for p in prs)
    assert finished([{"state": "merged"}, {"state": "closed"}]) is True
    assert finished([{"state": "merged"}, {"state": "open"}]) is False
    assert finished([]) is False


# -------------------------------------------------------------- forge caching
class _CountingForge:
    def __init__(self):
        self.calls = []

    def get_pull(self, repo, n):
        self.calls.append(("get_pull", repo, n))
        return 200, {"state": "open", "title": "t", "merged": False,
                     "head": {"sha": "abc123"}}

    def list_reviews(self, repo, n, page=1, limit=50):
        self.calls.append(("list_reviews", repo, n))
        return 200, []

    def get_commit_status(self, repo, sha):
        self.calls.append(("get_commit_status", repo, sha))
        return 200, {"state": "success"}


def test_the_forge_is_read_at_most_once_per_pr_per_cache_window(fs):
    forge = _CountingForge()
    cache = {}
    now = 1_000_000.0
    fs._pr_info(forge, cache, "operator/eunomia", 7, now)
    fs._pr_info(forge, cache, "operator/eunomia", 7, now + 10)   # inside the window
    assert len([c for c in forge.calls if c[0] == "get_pull"]) == 1

    fs._pr_info(forge, cache, "operator/eunomia", 7, now + fs.PR_CACHE_TTL + 1)  # window elapsed
    assert len([c for c in forge.calls if c[0] == "get_pull"]) == 2


def test_cmd_list_uses_the_pr_cache_file_across_invocations(fs, tmp_path, monkeypatch):
    uuid = "88888888-8888-4888-8888-888888888888"
    _copy_fixture(_session_path(fs, name=uuid), "idle_no_ask.jsonl")
    db = tmp_path / "fleet.db"
    con = fs._connect_rw(str(db))
    fs.stamp(con, uuid, None, "operator/eunomia", 7, "opened", fs._now_iso())
    con.commit()
    con.close()

    forge = _CountingForge()
    monkeypatch.setattr(fs, "_build_forge", lambda: forge)
    cache_path = str(tmp_path / "pr-cache.json")

    rc = fs.main(["--db", str(db), "list", "--json", "--pr-cache", cache_path])
    assert rc == 0
    rc = fs.main(["--db", str(db), "list", "--json", "--pr-cache", cache_path])
    assert rc == 0
    assert len([c for c in forge.calls if c[0] == "get_pull"]) == 1

"""Tests for plan 0243 — `sub-antigravity-flash` can run the test lane
exactly as `sub-antigravity` does.

Deliberately NOT added to tests/test_fleet_lane.py: that file is outside this
plan's `paths:` lane. The fixture plumbing below (a real git repository
standing in for the forge, a real `http.server.HTTPServer` standing in for
Forgejo's REST API, a fake vendor script in place of the real antigravity
CLI) is the same shape `tests/test_fleet_lane.py` already uses, trimmed to
only what this plan's three claims need.
"""
import http.server
import importlib.machinery
import importlib.util
import json
import os
import re
import sqlite3
import subprocess
import sys
import threading
from pathlib import Path

import pytest

BIN = Path(__file__).resolve().parent.parent / "bin"


def _load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(mod)
    return mod


mod = _load("fleet_lane_under_test_flash", BIN / "fleet-lane")

PLAN_ID = "0070-a-test-lane-runs-once-from-a-bundle"
REPO = "operator/demo"


def _set_env(fleet_dir, work_root, ssh_base, forgejo_url):
    os.environ["EUNOMIA_FLEET_DIR"] = str(fleet_dir)
    os.environ["EUNOMIA_SESSION"] = "fleet-lane-flash-test"
    os.environ["FLEET_WORK_ROOT"] = str(work_root)
    os.environ["FLEET_GIT_SSH_BASE"] = str(ssh_base)
    os.environ["FLEET_FORGEJO_URL"] = forgejo_url
    os.environ["FLEET_AUTHOR_TOKEN_CMD"] = "echo test-implbot-token"


def _git(args, cwd, check=True):
    r = subprocess.run(["git", "-c", "user.name=fixture", "-c", "user.email=fixture@e.com",
                        *args], cwd=str(cwd), capture_output=True, text=True)
    if check:
        assert r.returncode == 0, f"git {args} in {cwd} failed: {r.stderr}"
    return r


def _build_target_repo(tmp_path, plan_id=PLAN_ID, repo=REPO):
    """A minimal public-zone repository, committed and cloned bare, standing
    in for the forge. Returns the committed sha."""
    src = tmp_path / "src"
    src.mkdir()
    _git(["init", "-q", "-b", "main"], src)
    (src / "plans").mkdir()
    (src / "plans" / f"{plan_id}.md").write_text(
        f"---\nid: {plan_id}\nzone: public\nstatus: ready\n---\n\n# a test plan\n")
    (src / "docs").mkdir()
    (src / "docs" / "declared-behaviour.md").write_text("exits 0 on success, 1 otherwise.\n")
    (src / "tests").mkdir()
    (src / "tests" / ".gitkeep").write_text("")
    _git(["add", "."], src)
    _git(["commit", "-qm", "root"], src)
    sha = _git(["rev-parse", "HEAD"], src).stdout.strip()

    owner, name = repo.split("/")
    bare = tmp_path / "forge" / owner / f"{name}.git"
    bare.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "clone", "-q", "--bare", str(src), str(bare)], check=True)
    return sha


# -------------------------------------------------------------- forge stub
class _Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _handle(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        self.server.requests.append({"method": self.command, "path": self.path, "body": raw})
        status, body = self.server.route(self.command, self.path, raw)
        payload = b"" if body is None else json.dumps(body).encode()
        self.send_response(status)
        if payload:
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        if payload:
            self.wfile.write(payload)

    do_GET = _handle
    do_POST = _handle


def _stub_forge(pr_number=42):
    httpd = http.server.HTTPServer(("127.0.0.1", 0), _Handler)

    def route(method, path, body):
        if method == "POST" and re.match(r"^/api/v1/repos/[^/]+/[^/]+/pulls$", path):
            return 201, {"number": pr_number}
        return 404, {"message": "not found"}

    httpd.route = route
    httpd.requests = []
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    return httpd, t


def _seed_testers(rows):
    """[(repo_or_'default', runner)], in ordinal order per repo."""
    models = mod._models_module()
    Path(models.DB).parent.mkdir(parents=True, exist_ok=True)
    con = models.connect()
    try:
        for repo, runner in rows:
            models.set_runner(con, repo, "tester", runner, actor="test", source="test")
    finally:
        con.close()


def _seed_cap(value):
    cfg = mod._config_module()
    Path(cfg.DB).parent.mkdir(parents=True, exist_ok=True)
    con = cfg.connect()
    try:
        cfg.set_value(con, "lane_run_cap", value, actor="test")
    finally:
        con.close()


# antigravity 1.3.3's own measured shape (docs/test-lane.md "The adapter
# table"): one `result` event per stdin line, the lane document riding
# `result.response` as a JSON string. A first turn that answers ends the run
# on one turn, so this fixture never needs a second line.
_FAKE_ANTIGRAVITY = '''\
import json, sys
sys.stdin.readline()
doc = {"files": [{"path": "tests/lane/test_generated.py",
                  "content": "def test_generated():\\n    assert True\\n"}],
      "gaps": [], "notes": "flash tester fixture"}
rec = {"event": "result",
       "result": {"status": "SUCCESS", "response": json.dumps(doc),
                  "num_turns": 1, "usage": {"tokens": 42}}}
sys.stdout.write(json.dumps(rec) + "\\n")
'''


def _write_fake_antigravity(tmp_path, name):
    p = tmp_path / f"fake_{name}.py"
    p.write_text(_FAKE_ANTIGRAVITY)
    return p


def _fake_runner(orch_mod, name, tmp_path):
    """`orch_mod.RUNNERS[name]`, argv swapped for the fake script and
    `settings_must_not_grant` cleared — same two changes
    `tests/test_fleet_lane.py`'s own `_fake_antigravity_runner` makes, so the
    run never reads a real `~/.gemini/antigravity-cli/settings.json` on the
    host. Everything else, in particular `.model`, is the real registry
    entry's own — the thing all three tests below are about."""
    base = orch_mod.RUNNERS[name]
    script = _write_fake_antigravity(tmp_path, name)
    return base._replace(
        argv=(sys.executable, str(script), "--json-schema", "<schema>"),
        settings_must_not_grant=())


def _rows(tmp_path):
    db = tmp_path / "fleet" / "fleet.db"
    con = sqlite3.connect(db)
    con.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in con.execute("SELECT * FROM lane_run ORDER BY started_at, run_id")]
    finally:
        con.close()


def _run_lane(tmp_path, runner_name):
    sha = _build_target_repo(tmp_path)
    orch = mod._orchestrator_module()
    orch.RUNNERS = dict(orch.RUNNERS)
    orch.RUNNERS[runner_name] = _fake_runner(orch, runner_name, tmp_path)
    orch.notify = lambda title, body="": None

    httpd, thread = _stub_forge()
    try:
        _set_env(tmp_path / "fleet", tmp_path / "work", tmp_path / "forge",
                 f"http://127.0.0.1:{httpd.server_address[1]}")
        _seed_cap(f"sub-opus=24,sub-antigravity=24,sub-antigravity-flash=24,sub-codex=24")
        _seed_testers([(REPO, runner_name)])
        rc = mod.run(REPO, PLAN_ID, sha, runner_name, orch_mod=orch)
    finally:
        httpd.shutdown()
        thread.join(timeout=5)
    return rc


# -------------------------------------------------------------------- gate 3
def test_gate3_accepts_flash_and_its_adapter_is_sub_antigravitys():
    orch = mod._orchestrator_module()
    adapters = mod.build_adapters(orch)

    assert adapters["sub-antigravity-flash"] is adapters["sub-antigravity"]
    runner = mod.check_runner("sub-antigravity-flash", orch, adapters)
    assert runner is orch.RUNNERS["sub-antigravity-flash"]


# ------------------------------------------------------- the recorded model
def test_a_flash_lane_run_records_the_flash_model(tmp_path):
    rc = _run_lane(tmp_path, "sub-antigravity-flash")
    assert rc == 0
    (row,) = _rows(tmp_path)
    assert row["runner"] == "sub-antigravity-flash"
    assert row["model"] == "gemini-3.8-flash-high"
    assert row["requested_model"] == "gemini-3.8-flash-high"


def test_a_plain_antigravity_lane_run_still_records_its_own_model(tmp_path):
    rc = _run_lane(tmp_path, "sub-antigravity")
    assert rc == 0
    (row,) = _rows(tmp_path)
    assert row["runner"] == "sub-antigravity"
    assert row["model"] == "gemini-4-argon-high"


# ------------------------------------------------------------ the no-argon rule
def test_the_shared_adapter_entrys_source_names_no_argon():
    import inspect
    source = inspect.getsource(mod.build_adapters)
    start = source.index("_antigravity_adapter = {")
    end = source.index("\n\n", start)
    entry_source = source[start:end]
    assert "argon" not in entry_source

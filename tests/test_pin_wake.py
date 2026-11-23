"""Tests for plan 0250: a merge to `main` writes `<fleet dir>/pin-wake/
advance` (`bin/fleet-depsd`'s webhook) so `launchd/org.eunomia.
fleet-pin-advance.plist`'s `WatchPaths` starts `fleet-pin-advance` within the
latency of a directory watch, and `fleet-pin-advance` writes `<fleet dir>/
pin-advanced` on a genuine advance so `fleet-depsd`'s resident recompute loop
re-checks held `pin:` dependencies sooner than its poll backstop.
"""
import hashlib
import hmac
import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

BIN = Path(__file__).resolve().parent.parent / "bin"


# --------------------------------------------------------------- fleet-depsd

def _load_depsd():
    loader = importlib.machinery.SourceFileLoader("fleet_depsd_pin_wake", str(BIN / "fleet-depsd"))
    spec = importlib.util.spec_from_loader("fleet_depsd_pin_wake", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


DEPSD = _load_depsd()


@pytest.fixture(autouse=True)
def _isolated_fleet_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("EUNOMIA_FLEET_DIR", str(tmp_path / "fleet-dir"))
    monkeypatch.setenv("FLEET_DB", str(tmp_path / "fleet.db"))


@pytest.fixture(autouse=True)
def _reload_depsd(_isolated_fleet_dir):
    global DEPSD
    DEPSD = _load_depsd()


def _server(tmp_path, secret="s3cret", dispatch_repos=(), enrolled_repos=()):
    db = tmp_path / "fleet.db"
    import sqlite3
    con = sqlite3.connect(db)
    con.executescript(DEPSD.SCHEMA)
    con.commit()
    con.close()
    ctx = DEPSD._Ctx(str(db), "127.0.0.1")
    ctx.secret = secret
    ctx.lease_id = "lease-test"
    DEPSD.watch.repos = lambda: list(dispatch_repos)
    DEPSD.planreview._enrolled = lambda repo: repo in enrolled_repos
    from http.server import ThreadingHTTPServer
    srv = ThreadingHTTPServer(("127.0.0.1", 0), DEPSD.make_handler_class(ctx))
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    host, port = srv.server_address
    return srv, ctx, f"http://{host}:{port}"


def _sign(secret, body):
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def _push(base, secret, repo, ref="refs/heads/main"):
    body = json.dumps({"ref": ref, "repository": {"full_name": repo}}).encode()
    headers = {"X-Forgejo-Event": "push"}
    if secret is not None:
        headers["X-Forgejo-Signature"] = _sign(secret, body)
    req = urllib.request.Request(
        base + "/webhook/forgejo", data=body, method="POST", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status
    except urllib.error.HTTPError as e:
        return e.code


def _advance_wake():
    return DEPSD.pin_wake_dir() / "advance"


def test_a_push_to_a_dispatch_repo_writes_the_wake_and_sets_dirty(tmp_path):
    srv, ctx, base = _server(
        tmp_path, dispatch_repos=["operator/d"], enrolled_repos=["operator/d"])
    try:
        status = _push(base, "s3cret", "operator/d")
        assert status == 202
        assert ctx.dirty.is_set()
        rec = json.loads(_advance_wake().read_text())
        assert rec["repo"] == "operator/d"
    finally:
        srv.shutdown()
        srv.server_close()


def test_a_push_to_a_listed_non_dispatch_repo_writes_the_wake_not_dirty(tmp_path):
    srv, ctx, base = _server(
        tmp_path, dispatch_repos=[], enrolled_repos=["operator/l"])
    try:
        status = _push(base, "s3cret", "operator/l")
        assert status == 202
        assert not ctx.dirty.is_set()
        rec = json.loads(_advance_wake().read_text())
        assert rec["repo"] == "operator/l"
    finally:
        srv.shutdown()
        srv.server_close()


def test_a_push_to_another_branch_is_204_and_writes_no_wake(tmp_path):
    srv, ctx, base = _server(
        tmp_path, dispatch_repos=["operator/d"], enrolled_repos=["operator/d"])
    try:
        status = _push(base, "s3cret", "operator/d", ref="refs/heads/other")
        assert status == 204
        assert not ctx.dirty.is_set()
        assert not _advance_wake().exists()
    finally:
        srv.shutdown()
        srv.server_close()


def test_a_push_for_an_unlisted_repo_is_204_and_writes_no_wake(tmp_path):
    srv, ctx, base = _server(
        tmp_path, dispatch_repos=[], enrolled_repos=[])
    try:
        status = _push(base, "s3cret", "operator/unlisted")
        assert status == 204
        assert not _advance_wake().exists()
    finally:
        srv.shutdown()
        srv.server_close()


def test_a_bad_signature_is_401_and_writes_no_wake(tmp_path):
    srv, ctx, base = _server(
        tmp_path, dispatch_repos=["operator/d"], enrolled_repos=["operator/d"])
    try:
        body = json.dumps({"ref": "refs/heads/main",
                           "repository": {"full_name": "operator/d"}}).encode()
        req = urllib.request.Request(
            base + "/webhook/forgejo", data=body, method="POST",
            headers={"X-Forgejo-Event": "push",
                     "X-Forgejo-Signature": "0" * 64})
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req, timeout=5)
        assert e.value.code == 401
        assert not _advance_wake().exists()
    finally:
        srv.shutdown()
        srv.server_close()


def test_two_deliveries_in_a_row_leave_one_file_holding_the_second_repo(tmp_path):
    srv, ctx, base = _server(
        tmp_path, dispatch_repos=[],
        enrolled_repos=["operator/first", "operator/second"])
    try:
        assert _push(base, "s3cret", "operator/first") == 202
        assert _push(base, "s3cret", "operator/second") == 202
        names = list(DEPSD.pin_wake_dir().glob("*"))
        assert [p.name for p in names] == ["advance"]
        rec = json.loads(_advance_wake().read_text())
        assert rec["repo"] == "operator/second"
    finally:
        srv.shutdown()
        srv.server_close()


def test_an_unwritable_wake_dir_still_answers_202_and_warns(tmp_path, monkeypatch, capsys):
    srv, ctx, base = _server(
        tmp_path, dispatch_repos=[], enrolled_repos=["operator/l"])
    try:
        # A regular file where `pin_wake_dir()`'s PARENT must be a directory
        # makes `mkdir(parents=True, ...)` raise `NotADirectoryError` — an
        # `OSError` — without needing real filesystem permissions.
        blocker = tmp_path / "fleet-dir" / "blocked-pin-wake-parent"
        blocker.parent.mkdir(parents=True, exist_ok=True)
        blocker.write_text("not a directory")
        monkeypatch.setattr(DEPSD, "pin_wake_dir", lambda: blocker / "pin-wake")
        status = _push(base, "s3cret", "operator/l")
        assert status == 202
        err = capsys.readouterr().err
        assert "WARN" in err
    finally:
        srv.shutdown()
        srv.server_close()


def test_serve_once_dry_run_leaves_no_pin_wake_dir(tmp_path):
    db = tmp_path / "fleet.db"
    args = type("Args", (), {"once": True, "dry_run": True, "db": str(db)})()
    rc = DEPSD.cmd_serve(args)
    assert rc == 0
    assert not DEPSD.pin_wake_dir().exists()


# ----------------------------------------------------- the recompute loop

def test_pin_advanced_present_before_start_does_not_itself_set_dirty(tmp_path):
    DEPSD.lib.fleet_dir().mkdir(parents=True, exist_ok=True)
    (DEPSD.lib.fleet_dir() / "pin-advanced").write_text(
        json.dumps({"at": time.time(), "pins": []}))
    # the fingerprint `cmd_serve` would record at start-up, BEFORE the loop
    # ever calls `_check_pin_advanced`
    start_fp = DEPSD._pin_advanced_fingerprint()
    ctx = DEPSD._Ctx(str(tmp_path / "fleet.db"), "127.0.0.1")
    assert not ctx.dirty.is_set()
    same_fp = DEPSD._check_pin_advanced(ctx, start_fp)
    assert not ctx.dirty.is_set()
    assert same_fp == start_fp


def test_a_missing_pin_advanced_file_is_never_a_change(tmp_path):
    ctx = DEPSD._Ctx(str(tmp_path / "fleet.db"), "127.0.0.1")
    assert DEPSD._pin_advanced_fingerprint() is None
    fp = DEPSD._check_pin_advanced(ctx, None)
    assert fp is None
    assert not ctx.dirty.is_set()


def test_pin_advanced_write_sets_dirty_within_five_seconds_of_a_running_check(tmp_path):
    """A small real loop stands in for `cmd_serve`'s own — calling
    `_check_pin_advanced` on a short tick, the same shape the resident
    service's `while not stop["now"]` loop uses — so this proves the
    DETECTION latency the plan promises ("at least every five seconds")
    without needing the full resident service's lease, lock and signal
    machinery."""
    ctx = DEPSD._Ctx(str(tmp_path / "fleet.db"), "127.0.0.1")
    fp_box = {"fp": DEPSD._pin_advanced_fingerprint()}
    assert fp_box["fp"] is None
    stop = {"now": False}

    def _loop():
        while not stop["now"]:
            fp_box["fp"] = DEPSD._check_pin_advanced(ctx, fp_box["fp"])
            time.sleep(0.05)

    t = threading.Thread(target=_loop, daemon=True)
    t.start()
    try:
        assert not ctx.dirty.is_set()
        DEPSD.lib.fleet_dir().mkdir(parents=True, exist_ok=True)
        (DEPSD.lib.fleet_dir() / "pin-advanced").write_text(
            json.dumps({"at": time.time(), "pins": [{"path": "p", "commit": "c"}]}))
        deadline = time.time() + 5
        while time.time() < deadline and not ctx.dirty.is_set():
            time.sleep(0.05)
        assert ctx.dirty.is_set(), "a pin-advanced change must set dirty within 5s"
    finally:
        stop["now"] = True
        t.join(timeout=2)


# --------------------------------------------------------------- the plist

def test_the_shipped_plist_watches_pin_wake_and_keeps_the_fallback_timer():
    import plistlib
    path = BIN.parent / "launchd" / "org.eunomia.fleet-pin-advance.plist"
    with open(path, "rb") as f:
        d = plistlib.load(f)
    assert d["WatchPaths"] == ["/Users/operator/dev/.fleet/pin-wake"]
    assert d["StartInterval"] == 1800
    assert d["RunAtLoad"] is True


# ---------------------------------------------------------- fleet-pin-advance

_PIN_ADVANCE_ENV = ("FLEET_WATCH_REPOS", "FLEET_WATCH_CAP", "FLEET_OPERATOR_UID",
                    "FLEET_PR_PAGE_CAP", "FLEET_ORCHESTRATOR", "FLEET_NTFY_URL",
                    "FLEET_IMPLEMENTER_UIDS", "FLEET_IMPLEMENTER_LOGINS",
                    "FLEET_AGENT_ACCOUNTS", "FLEET_PINS", "FLEET_FORGEJO_URL",
                    "FLEET_BROKER_SOCKET")


def _load_pin_advance(fleet_dir, **env):
    os.environ["EUNOMIA_FLEET_DIR"] = str(fleet_dir)
    os.environ["EUNOMIA_SESSION"] = "pin-wake-test"
    os.environ.pop("EUNOMIA_LEDGER_HOST", None)
    for k in _PIN_ADVANCE_ENV:
        os.environ.pop(k, None)
    os.environ["FLEET_SPAWN"] = "popen"
    for k, v in env.items():
        os.environ[k] = v
    loader = importlib.machinery.SourceFileLoader(
        "fleet_pin_advance_pin_wake", str(BIN / "fleet-pin-advance"))
    spec = importlib.util.spec_from_loader("fleet_pin_advance_pin_wake", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    mod.notify_calls = []
    mod.watch.notify = lambda title, body, label=None: (
        mod.notify_calls.append((title, body, label)), True)[1]
    return mod


def _pin_repo(tmp_path, name="origin"):
    origin = tmp_path / (name + ".git")
    work = tmp_path / (name + "-work")
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    subprocess.run(["git", "clone", "-q", str(origin), str(work)], check=True)
    for cmd in (["config", "user.email", "t@t"], ["config", "user.name", "t"]):
        subprocess.run(["git", "-C", str(work)] + cmd, check=True)
    (work / "f").write_text("one\n")
    subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(work), "commit", "-qm", "one"], check=True)
    subprocess.run(["git", "-C", str(work), "branch", "-M", "main"], check=True)
    subprocess.run(["git", "-C", str(work), "push", "-q", "-u", "origin", "main"], check=True)
    pin = tmp_path / (name + "-pin")
    subprocess.run(["git", "-C", str(work), "worktree", "add", "--detach",
                    str(pin), "origin/main"], check=True, capture_output=True)
    return work, pin


def _advance_origin(work, content="two\n"):
    (work / "f").write_text(content)
    subprocess.run(["git", "-C", str(work), "commit", "-qam", "advance"], check=True)
    subprocess.run(["git", "-C", str(work), "push", "-q"], check=True)


def _vouch(mod):
    mod.watch.broker_verdict = lambda repo: (mod.watch.PROT_OK, "", None)


def _head(path):
    return subprocess.run(["git", "-C", str(path), "rev-parse", "HEAD"],
                          capture_output=True, text=True).stdout.strip()


def test_an_advance_writes_pin_advanced_naming_the_pin_and_commit(tmp_path):
    work, pin = _pin_repo(tmp_path)
    _advance_origin(work)
    target = subprocess.run(["git", "-C", str(work), "rev-parse", "origin/main"],
                            capture_output=True, text=True).stdout.strip()
    mod = _load_pin_advance(tmp_path / "fleet", FLEET_PINS=str(pin))
    _vouch(mod)
    advanced, refused = mod.run()
    assert refused == []
    assert [p for p, _ in advanced] == [str(pin)]
    rec = json.loads(mod.pin_advanced_path().read_text())
    assert rec["pins"] == [{"path": str(pin), "commit": target}]


def test_a_run_that_advances_nothing_leaves_no_pin_advanced_file(tmp_path):
    _, pin = _pin_repo(tmp_path)   # already current — nothing to advance
    mod = _load_pin_advance(tmp_path / "fleet", FLEET_PINS=str(pin))
    _vouch(mod)
    advanced, refused = mod.run()
    assert advanced == [] and refused == []
    assert not mod.pin_advanced_path().exists()


def test_a_dry_run_that_would_advance_leaves_no_pin_advanced_file(tmp_path):
    work, pin = _pin_repo(tmp_path)
    _advance_origin(work)
    mod = _load_pin_advance(tmp_path / "fleet", FLEET_PINS=str(pin))
    _vouch(mod)
    advanced, refused = mod.run(dry_run=True)
    assert refused == []
    assert [p for p, _ in advanced] == [str(pin)]
    assert not mod.pin_advanced_path().exists()


def test_every_run_creates_pin_wake_dir_and_removes_nothing_in_it(tmp_path):
    fleet_dir = tmp_path / "fleet"
    mod = _load_pin_advance(fleet_dir)
    assert mod.watch.pins() == []
    pin_wake = mod.pin_wake_dir()
    pin_wake.mkdir(parents=True)
    stray = pin_wake / "advance"
    stray.write_text('{"repo": "operator/stray", "at": 1}')
    rc = mod.main([])
    assert rc == 0
    assert pin_wake.is_dir()
    assert stray.read_text() == '{"repo": "operator/stray", "at": 1}'


def test_pin_wake_dir_is_created_even_with_no_pins_configured(tmp_path):
    fleet_dir = tmp_path / "fleet"
    mod = _load_pin_advance(fleet_dir)
    assert not mod.pin_wake_dir().exists()
    rc = mod.main([])
    assert rc == 0
    assert mod.pin_wake_dir().is_dir()

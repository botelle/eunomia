"""fleet-deploy image bindings (plan 0255): a merge to an edgehost service's main
is built, restarted, verified and rolled back by the deployer on this machine.

There is no edgehost here. A fake `ssh` on PATH answers `-O check` (up only while
`master_up` exists), logs every remote command and then runs it locally under
a sandbox HOME, where fake `podman`, `systemctl` and `ps` (one script, state in
a JSON file) stand in for the host. Nothing touches a real network or podman."""
import http.server
import importlib.machinery
import importlib.util
import json
import os
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

BIN = Path(__file__).resolve().parent.parent / "bin"
IMAGE = "localhost/intakebot"
EXPECT = "intakebot-ok"

_ENV = ("FLEET_ENVIRONMENTS_CONF", "FLEET_SERVICES_CONF", "FLEET_DEPLOY_POLL",
        "EUNOMIA_FLEET_DIR", "EUNOMIA_SESSION", "EUNOMIA_LEDGER_HOST",
        "FLEET_NTFY_URL", "FLEET_PINS", "FLEET_LAUNCH_AGENTS_DIR")

SIM = r'''#!/usr/bin/env python3
import json, os, sys, glob, hashlib
from pathlib import Path
D = Path(os.environ["SIM_DIR"]); S = D / "state.json"
st = json.loads(S.read_text())
name = Path(sys.argv[0]).name
a = sys.argv[1:]
def save(): S.write_text(json.dumps(st))
def ledger():
    f = Path(os.environ["EUNOMIA_FLEET_DIR"]) / "events.jsonl"
    evs = [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []
    n = sum(1 for e in evs if e["type"] == "deploy-started")
    leases = [json.loads(p.read_text()) for p in (Path(os.environ["EUNOMIA_FLEET_DIR"]) / "leases").glob("*.json")]
    return n, sum(1 for l in leases if l.get("state") == "active")
def die(msg, rc=1):
    print(msg, file=sys.stderr); sys.exit(rc)
st["calls"].append([name] + a)
if name == "ps":
    print("Mon Dec  1 10:00:00 2026"); save(); sys.exit(0)
if name == "systemctl":
    assert a[0] == "--user", a
    if a[1] == "restart":
        if st["restart_fail"]: save(); die("Job failed")
        st["pid"] += 1
        st["running"] = st["images"].get(st["image"] + ":latest")
        save(); sys.exit(0)
    if a[1] == "show":
        print("MainPID=%d" % st["pid"]); print("ActiveState=%s" % st["state"]); save(); sys.exit(0)
    die("unexpected " + repr(a))
if name == "podman":
    if a[0] == "build":
        f, tag, ctx = a[a.index("-f") + 1], a[a.index("-t") + 1], a[-1]
        assert os.path.isfile(f) and os.path.isdir(ctx), (f, ctx)
        st["built_from"].append(f)
        if st["build_fail"]: save(); die("STEP 3: RUN false\nboom")
        sha = tag.rsplit(":", 1)[1]
        bad = any(sha.startswith(x) for x in st["bad_shas"])
        st["images"][tag] = ("bad-" if bad else "good-") + hashlib.sha1(tag.encode()).hexdigest()
        save(); sys.exit(0)
    if a[:2] == ["image", "exists"]:
        save(); sys.exit(0 if a[2] in st["images"] else 1)
    if a[:2] == ["image", "inspect"]:
        save()
        if a[-1] in st["images"]: print(st["images"][a[-1]]); sys.exit(0)
        sys.exit(1)
    if a[0] == "tag":
        src, dst = a[1], a[2]
        if dst.endswith(":latest"):
            st["latest_tagged_at"].append(list(ledger()))
        full = [v for v in st["images"].values() if v.startswith(src)]
        st["images"][dst] = st["images"][src] if src in st["images"] else (full[0] if full else src)
        save(); sys.exit(0)
    if a[0] == "ps":
        save()
        if st["running"]: print(st["running"][:12])
        sys.exit(0)
    if a[0] == "rmi":
        st["images"].pop(a[1], None); st["removed"].append(a[1]); save(); sys.exit(0)
die("unexpected " + name + repr(a))
'''

SSH = r'''#!/bin/bash
echo "$*" >> "$SIM_DIR/ssh.log"
if [[ "$*" == *"-O check"* ]]; then
  [ -f "$SIM_DIR/master_up" ] && exit 0
  echo "No ControlPath specified" >&2; exit 255
fi
cmd="${@: -1}"
HOME="$SIM_DIR/home" PATH="$SIM_DIR/bin:$PATH" exec bash -c "$cmd"
'''


def g(path, *args):
    return subprocess.run(["git", "-C", str(path), *args], check=True,
                          capture_output=True, text=True).stdout.strip()


class Rig:
    def __init__(self, tmp_path, monkeypatch):
        self.tmp = tmp_path
        for k in _ENV:
            monkeypatch.delenv(k, raising=False)
        self.fleet = tmp_path / "fleet"
        monkeypatch.setenv("EUNOMIA_FLEET_DIR", str(self.fleet))
        monkeypatch.setenv("FLEET_DEPLOY_POLL", "0.01")
        monkeypatch.setenv("FLEET_SPAWN", "popen")

        self.sim = tmp_path / "sim"
        (self.sim / "bin").mkdir(parents=True)
        (self.sim / "home").mkdir()
        (self.sim / "master_up").write_text("")
        script = self.sim / "sim.py"
        script.write_text(SIM)
        for n in ("podman", "systemctl", "ps"):
            (self.sim / "bin" / n).symlink_to(script)
        script.chmod(0o755)
        ssh = tmp_path / "bin" / "ssh"
        ssh.parent.mkdir()
        ssh.write_text(SSH)
        ssh.chmod(0o755)
        monkeypatch.setenv("SIM_DIR", str(self.sim))
        monkeypatch.setenv("PATH", f"{ssh.parent}{os.pathsep}{os.environ['PATH']}")
        self.state = {"images": {IMAGE + ":prev": "oldprev", "base": "baseimg0000000000"},
                      "running": "baseimg0000000000", "pid": 100, "state": "active",
                      "image": IMAGE, "calls": [], "built_from": [], "removed": [],
                      "latest_tagged_at": [], "build_fail": False, "restart_fail": False,
                      "bad_shas": []}
        self.state["images"][IMAGE + ":latest"] = "baseimg0000000000"
        self.save()

        origin = tmp_path / "origin.git"
        self.work = tmp_path / "work"
        self.pin = tmp_path / "pin"
        subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
        subprocess.run(["git", "clone", "-q", str(origin), str(self.work)],
                       check=True, capture_output=True)
        g(self.work, "config", "user.email", "t@t")
        g(self.work, "config", "user.name", "t")
        self.manifest = {"v": 1, "name": "intakebot", "artifact": "image",
                         "build": {"containerfile": "deploy/Containerfile", "context": "."},
                         "health": {"path": "/healthz", "expect": EXPECT, "timeout_s": 1},
                         "deps": ["intakebot.container"]}
        self.c1 = self.commit()
        g(self.work, "branch", "-M", "main")
        g(self.work, "push", "-q", "-u", "origin", "main")
        g(self.work, "worktree", "add", "-q", "--detach", str(self.pin), "origin/main")

        rig = self

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                run = rig.read()["running"] or ""
                self.send_response(200)
                self.end_headers()
                self.wfile.write((EXPECT if not run.startswith("bad-") else "nope").encode())

            def log_message(self, *a):
                pass
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

        (tmp_path / "services.conf").write_text(
            "service: edgehost:intakebot supervisor=systemd domain=user "
            "primary=intakebot.service also=- config=-\n")
        (tmp_path / "environments.conf").write_text(
            f"bind: dev:intakebot provider=homefleet repo=operator/intakebot service=edgehost:intakebot "
            f"image={IMAGE} pin={self.pin} "
            f"base_url=http://127.0.0.1:{self.srv.server_address[1]}\n")
        monkeypatch.setenv("FLEET_SERVICES_CONF", str(tmp_path / "services.conf"))
        monkeypatch.setenv("FLEET_ENVIRONMENTS_CONF", str(tmp_path / "environments.conf"))

        loader = importlib.machinery.SourceFileLoader("fleet_deploy_img_t", str(BIN / "fleet-deploy"))
        spec = importlib.util.spec_from_loader("fleet_deploy_img_t", loader)
        self.mod = importlib.util.module_from_spec(spec)
        loader.exec_module(self.mod)
        self.pages = []
        m = self.mod
        m.watch.notify = lambda title, body, label=None: (
            self.pages.append((title, body)), True)[1]
        m.watch.broker_verdict = lambda repo: (m.watch.PROT_OK, "", None)

    # sim state
    def read(self):
        return json.loads((self.sim / "state.json").read_text())

    def save(self):
        (self.sim / "state.json").write_text(json.dumps(self.state))

    def update(self, **kw):
        self.state = self.read()
        self.state.update(kw)
        self.save()

    def commit(self, manifest=None, files=None):
        (self.work / "deploy").mkdir(exist_ok=True)
        (self.work / "deploy" / "manifest.json").write_text(
            json.dumps(manifest if manifest is not None else self.manifest))
        (self.work / "deploy" / "Containerfile").write_text("FROM scratch\n")
        for name, text in (files or {}).items():
            (self.work / name).write_text(text)
        g(self.work, "add", "-A")
        g(self.work, "commit", "-q", "--allow-empty", "-m", "c " + os.urandom(3).hex())
        return g(self.work, "rev-parse", "HEAD")

    def push(self, **kw):
        sha = self.commit(**kw)
        g(self.work, "push", "-q", "origin", "main")
        return sha

    def run(self, **kw):
        return self.mod.run(**kw)["dev:intakebot"]

    def raw_events(self):
        p = self.fleet / "events.jsonl"
        return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []

    def events(self):
        return [(e["type"], e["sha"], e["detail"].get("kind")) for e in self.raw_events()
                if e["type"].startswith("deploy-")]

    def ssh_log(self):
        p = self.sim / "ssh.log"
        return p.read_text().splitlines() if p.exists() else []

    def calls(self, name):
        return [c[1:] for c in self.read()["calls"] if c[0] == name]

    def build_dirs(self):
        d = self.sim / "home" / ".cache" / "fleet-deploy"
        return sorted(p.name for p in d.iterdir()) if d.exists() else []


@pytest.fixture
def rig(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    yield r
    r.srv.shutdown()


def deployed_once(r):
    """Get one verified deploy of c1 onto the books."""
    assert r.run() == "verified"
    assert ("deploy-verified", r.c1, "deploy") in r.events()


# ------------------------------------------------------------------ D1

GOOD = {"v": 1, "name": "intakebot", "artifact": "image",
        "build": {"containerfile": "deploy/Containerfile", "context": "."},
        "health": {"path": "/healthz", "expect": "ok"}}


def test_an_image_manifest_with_a_build_object_validates(rig):
    assert rig.mod.validate_manifest(GOOD) == []
    assert rig.mod.validate_manifest({k: v for k, v in GOOD.items() if k != "build"}) == []


@pytest.mark.parametrize("mutate,needle", [
    (lambda m: m["build"].update(containerfile="../Containerfile"), "build.containerfile"),
    (lambda m: m["build"].update(containerfile="/etc/Containerfile"), "build.containerfile"),
    (lambda m: m["build"].update(context="/"), "build.context"),
    (lambda m: m["build"].update(tag="x"), "unknown key build.tag"),
    (lambda m: m.update(artifact="repo"), "build is only valid"),
    (lambda m: m.pop("artifact"), "build is only valid"),
    (lambda m: m.update(artifact="zip"), "artifact must be one of"),
    (lambda m: m["build"].update(containerfile="localhost/x"), "names a host"),
])
def test_image_manifest_refusals(rig, mutate, needle):
    m = json.loads(json.dumps(GOOD))
    mutate(m)
    assert any(needle in e for e in rig.mod.validate_manifest(m)), rig.mod.validate_manifest(m)


def test_a_repo_artifact_with_no_build_is_unchanged(rig):
    m = {k: v for k, v in GOOD.items() if k != "build"}
    assert rig.mod.validate_manifest(dict(m, artifact="repo")) == []


# ------------------------------------------------------------------ D3 binding

def test_an_image_binding_may_name_another_host_but_needs_a_systemd_row(rig, tmp_path):
    b = rig.mod.parse_bindings()["dev:intakebot"]
    assert b["image"] == IMAGE and b["host"] == "edgehost"
    (tmp_path / "services.conf").write_text(
        "service: edgehost:intakebot supervisor=launchd domain=gui primary=x also=- config=-\n")
    with pytest.raises(SystemExit):
        rig.mod.parse_bindings()


# ------------------------------------------------------------------ the happy path

def test_a_remote_deploy_builds_the_tag_retags_latest_under_the_lease_and_verifies(rig):
    sha = rig.c1
    assert rig.run() == "verified"
    st = rig.read()
    # built only <image>:<sha12>, from the unpacked archive in a mktemp dir
    assert (IMAGE + ":" + sha[:12]) in st["images"]
    assert len(st["built_from"]) == 1
    assert "/.cache/fleet-deploy/intakebot." in st["built_from"][0]
    assert st["built_from"][0].endswith("/deploy/Containerfile")
    assert not [c for c in rig.calls("podman") if c[0] == "build" and ":latest" in " ".join(c)]
    # :latest moved exactly once, with deploy-started on the ledger and the lease active
    assert st["latest_tagged_at"] == [[1, 1]]
    # the restart went over ssh through fleet-svc's gate
    assert ["--user", "restart", "intakebot.service"] in rig.calls("systemctl")
    assert st["running"] == st["images"][IMAGE + ":" + sha[:12]]
    assert rig.events()[-2:] == [("deploy-started", sha, "deploy"),
                                 ("deploy-verified", sha, "deploy")]
    assert g(rig.pin, "rev-parse", "HEAD") == sha          # the pin moved
    assert rig.build_dirs() == []                          # and the directory is gone
    # the lease was bound on the local ledger with the remote pid
    leases = [json.loads(p.read_text()) for p in (rig.fleet / "leases").glob("*.json")]
    assert all(l.get("state") != "active" for l in leases)        # released
    assert rig.pages == []


def test_the_first_deploy_never_records_a_verified_for_the_pin_head(rig):
    """The pin is already at main with no deploy-verified: that deploys; it is
    neither `current` nor baselined."""
    assert g(rig.pin, "rev-parse", "HEAD") == rig.c1
    assert rig.run() == "verified"
    assert not [e for e in rig.events() if e[2] == "baseline"]
    assert rig.run() == "current"


def test_the_first_deploy_tags_the_running_image_before_anything_else(rig):
    rig.run()
    pc = rig.calls("podman")
    first_tag = next(i for i, c in enumerate(pc) if c[0] == "tag")
    assert pc[first_tag][2] == IMAGE + ":fleet-deploy-baseline"
    assert first_tag < next(i for i, c in enumerate(pc) if c[0] == "build")
    assert IMAGE + ":fleet-deploy-baseline" in rig.read()["images"]


def test_no_running_image_refuses_the_first_deploy_and_pages_once(rig):
    rig.update(running=None)
    assert rig.run() == "refused: baseline"
    assert rig.run() == "refused: baseline"
    assert len(rig.pages) == 1 and "no running image to preserve" in rig.pages[0][1]
    assert not rig.calls("podman") or not [c for c in rig.calls("podman") if c[0] == "build"]
    assert rig.events() == []


# ------------------------------------------------------------------ refusals

def test_a_refused_lease_leaves_latest_untouched(rig):
    claim = rig.mod.claim
    os.environ["EUNOMIA_SESSION"] = "someone-else"
    rig.mod.lib.touch_heartbeat("someone-else")
    res = rig.mod._quiet(claim.main, ["--assign", json.dumps(
        {"type": "service", "host": "edgehost", "service": "edgehost:intakebot"}),
        "--holder", "someone-else"])
    assert res[0] == 0
    assert rig.run() == "lease-refused"
    st = rig.read()
    assert st["latest_tagged_at"] == []
    assert st["images"][IMAGE + ":latest"] == "baseimg0000000000"
    assert not [c for c in rig.calls("systemctl") if "restart" in c]
    assert rig.events() == []
    assert rig.build_dirs() == []


def test_a_failed_build_pages_once_emits_nothing_and_does_not_restart(rig):
    rig.update(build_fail=True)
    assert rig.run() == "build-failed"
    assert rig.run() == "skipped: build failed for this target"
    assert len(rig.pages) == 1 and "boom" in rig.pages[0][1]
    assert rig.events() == []
    assert not [c for c in rig.calls("systemctl") if "restart" in c]
    assert rig.read()["latest_tagged_at"] == []
    assert rig.build_dirs() == []                      # removed on failure too
    # `retry` ignores the skip and builds again
    rig.update(build_fail=False)
    assert rig.mod.run(retry=True)["dev:intakebot"] == "verified"


def test_a_changed_container_file_is_refused_and_paged_once(rig):
    deployed_once(rig)
    rig.push(files={"intakebot.container": "[Container]\n"})
    before = len(rig.calls("podman"))
    assert rig.run() == "refused: deps"
    assert rig.run() == "refused: deps"
    assert len(rig.pages) == 1 and "host preparation needed" in rig.pages[0][1]
    assert len(rig.calls("podman")) == before


def test_no_control_master_skips_and_runs_nothing_then_pages_after_ten_minutes(rig):
    (rig.sim / "master_up").unlink()
    assert rig.run() == "skipped: no ControlMaster"
    assert rig.pages == []
    assert rig.read()["calls"] == []
    assert rig.run() == "skipped: no ControlMaster"       # still inside the 10 minutes
    assert rig.pages == []
    marker_dir = rig.fleet / "deploy-pages"
    for p in marker_dir.iterdir():
        os.utime(p, (time.time() - 700, time.time() - 700))
    assert rig.run() == "skipped: no ControlMaster"
    assert rig.run() == "skipped: no ControlMaster"
    assert len(rig.pages) == 1 and "no ssh ControlMaster to edgehost" in rig.pages[0][1]
    assert rig.read()["calls"] == []
    assert all("-O check" in l for l in rig.ssh_log())


def test_a_repository_with_no_manifest_is_waiting_and_pages_once(rig):
    g(rig.work, "rm", "-q", "-r", "deploy")
    g(rig.work, "commit", "-q", "-m", "drop manifest")
    g(rig.work, "push", "-q", "origin", "main")
    assert rig.run() == "waiting"
    assert rig.run() == "waiting"
    assert len(rig.pages) == 1 and "manifest" in rig.pages[0][1]
    assert rig.read()["calls"] == [] and rig.events() == []


def test_a_repository_with_no_containerfile_is_waiting(rig):
    g(rig.work, "rm", "-q", "deploy/Containerfile")
    g(rig.work, "commit", "-q", "-m", "drop containerfile")
    g(rig.work, "push", "-q", "origin", "main")
    assert rig.run() == "waiting"
    assert "no deploy/Containerfile" in rig.pages[0][1]


# ------------------------------------------------------------------ rollback

def test_a_failed_check_rolls_back_to_the_last_verified_tag_and_pages(rig):
    deployed_once(rig)
    bad = rig.push()
    rig.update(bad_shas=[bad[:12]])
    assert rig.run() == "rolled-back"
    st = rig.read()
    assert st["running"] == st["images"][IMAGE + ":" + rig.c1[:12]]
    assert st["images"][IMAGE + ":latest"] == st["images"][IMAGE + ":" + rig.c1[:12]]
    assert rig.events()[-3:] == [("deploy-started", bad, "deploy"),
                                 ("deploy-started", rig.c1, "rollback"),
                                 ("deploy-verified", rig.c1, "rollback")]
    assert len(rig.pages) == 1 and "rolled back" in rig.pages[0][0].lower()
    assert g(rig.pin, "rev-parse", "HEAD") == rig.c1       # the pin does not move
    assert rig.run() == "skipped: already attempted"


def test_a_first_deploy_that_fails_rolls_back_to_the_baseline_with_no_verified(rig):
    rig.update(bad_shas=[rig.c1[:12]])
    assert rig.run() == "rolled-back"
    st = rig.read()
    assert st["running"] == "baseimg0000000000"
    evs = rig.raw_events()
    assert [(e["type"], e["sha"], e["detail"].get("kind")) for e in evs
            if e["type"].startswith("deploy-")] == [
        ("deploy-started", rig.c1, "deploy"), ("deploy-started", rig.c1, "rollback")]
    rb = [e for e in evs if e["type"] == "deploy-started"][-1]
    assert rb["detail"]["to"] == "fleet-deploy-baseline"
    assert not [e for e in evs if e["type"] == "deploy-verified"]
    assert len(rig.pages) == 1
    assert g(rig.pin, "rev-parse", "HEAD") == rig.c1


def test_a_missing_rollback_image_pages_and_rebuilds_nothing(rig):
    deployed_once(rig)
    bad = rig.push()
    st = rig.read()
    st["images"].pop(IMAGE + ":" + rig.c1[:12])
    rig.update(images=st["images"], bad_shas=[bad[:12]])
    assert rig.run() == "rollback-failed"
    assert len(rig.calls("podman")) and \
        len([c for c in rig.calls("podman") if c[0] == "build"]) == 2   # c1 once, bad once
    assert len(rig.pages) == 1 and "gone" in rig.pages[0][1]


# ------------------------------------------------------------------ prune and sweep

def test_prune_keeps_the_last_three_verified_tags_and_never_hand_tags(rig):
    shas = [rig.c1]
    assert rig.run() == "verified"
    for _ in range(4):
        shas.append(rig.push())
        assert rig.run() == "verified"
    images = rig.read()["images"]
    for old in shas[:2]:
        assert IMAGE + ":" + old[:12] not in images
    for kept in shas[2:]:
        assert IMAGE + ":" + kept[:12] in images
    assert IMAGE + ":prev" in images
    assert IMAGE + ":fleet-deploy-baseline" in images
    assert all(r.endswith(tuple(s[:12] for s in shas)) for r in rig.read()["removed"])


def test_a_leftover_build_directory_is_removed_at_the_next_cycle(rig):
    left = rig.sim / "home" / ".cache" / "fleet-deploy" / "intakebot.AbC123"
    left.mkdir(parents=True)
    other = rig.sim / "home" / ".cache" / "fleet-deploy" / "oracle.AbC123"
    other.mkdir()
    assert rig.run() == "verified"
    assert not left.exists() and other.exists()


def test_the_build_directory_parent_is_private(rig):
    rig.run()
    d = rig.sim / "home" / ".cache" / "fleet-deploy"
    assert stat.S_IMODE(d.stat().st_mode) == 0o700


def test_every_remote_command_goes_over_the_reuse_only_ssh(rig):
    rig.run()
    conns = [l for l in rig.ssh_log() if "-O check" not in l]
    assert conns and all("ControlMaster=no" in l and "ProxyCommand=false" in l for l in conns)

#!/usr/bin/env python3
"""Tests for bin/fleet-usage (plan 0269): every fleet job's peak memory and CPU.

Run: python3 -m pytest tests/test_fleet_usage.py -q      (stdlib only)

NOTHING HERE DIALS A REAL HOST. `ps` output, event.json and /api/ps documents
are fed through the agent's seams, and the pull and install run through a fake
`ssh` (a shell script that records its arguments and runs the remote command
locally under a per-host fake HOME). The ps fixtures are WRITTEN BY HAND in the
shape `ps -axwwo pid=,ppid=,rss=,time=,user=,command=` has on macOS, from the
process shapes plan 0269 §2 measured on cihost, buildhost and opshost on 2026-12-05 and
06; none was captured from a live host. Credential-shaped values are built from
halves so this file holds none.
"""
import importlib.machinery
import importlib.util
import hashlib
import json
import os
import sqlite3
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

BIN = Path(__file__).resolve().parent.parent / "bin"
ROOT = BIN.parent
T0 = 1796500000          # a whole minute: 2026-12-05T20:26:40Z is not; see _align
T0 -= T0 % 60

TOKEN = "gh" + "p_" + "q1w2e3r4t5" * 3


def _load(name):
    loader = importlib.machinery.SourceFileLoader(name.replace("-", "_"), str(BIN / name))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


@pytest.fixture
def fu():
    return _load("fleet-usage")


def ps(*rows):
    """rows: (pid, ppid, rss_mb, time, command) -> macOS `ps` text."""
    return "\n".join("%d %d %d %s operator %s" % (pid, ppid, int(mb * 1024), t, cmd)
                     for pid, ppid, mb, t, cmd in rows)


DIR = "/Users/operator/.cache/act/0123456789abcdef"
DAEMON = (100, 1, 40, "0:30.00", "/opt/homebrew/bin/forgejo-runner daemon")
SH = "bash --noprofile --norc -e -o pipefail %s/act/workflow/%d.sh"


def _agent(fu, tmp_path, frames, **kw):
    """An Agent whose `ps` reads from a mutable list holder."""
    holder = {"procs": ""}
    kw.setdefault("probes", {})
    ag = fu.Agent("cihost", state_dir=tmp_path / "state",
                  ps_fn=lambda: fu.parse_ps(holder["procs"]) if holder["procs"] is not None else None,
                  mem_fn=lambda: (8 * 10**9, 2 * 10**9), platform="darwin",
                  read_event=kw.pop("read_event", lambda d: (
                      {"repository": "operator/eunomia", "head_sha": "a" * 40}, "")),
                  exec_fn=kw.pop("exec_fn", lambda: None),
                  loadavg_fn=lambda: (1.0, 2.0, 3.0), agent_path=BIN / "fleet-usage", **kw)
    return ag, holder


def _jobs(tmp_path):
    out = []
    for f in sorted((tmp_path / "state").glob("jobs-*.jsonl")):
        out += [json.loads(l) for l in f.read_text().splitlines()]
    return out


def _run(ag, holder, start, seconds, procs):
    for i in range(seconds):
        holder["procs"] = procs(i) if callable(procs) else procs
        ag.step(start + i)
    return start + seconds


# --- 1. two steps, a gap, one job ------------------------------------------

def test_two_steps_with_a_gap_are_one_ci_job_and_its_peak_is_the_largest_whole_tree(fu, tmp_path):
    ag, h = _agent(fu, tmp_path, None)

    def step1(i):       # xcodebuild peaks at tick 3, SWBBuildService at tick 6
        xc = 253 if i == 3 else 100
        swb = 640 if i == 6 else 200
        return ps(DAEMON, (200, 100, 2, "0:00.01", SH % (DIR, 1)),
                  (201, 200, xc, "0:%02d.00" % (i + 1), "xcodebuild test -scheme X"),
                  (202, 201, swb, "0:%02d.00" % (i + 2), "SWBBuildService"))
    t = _run(ag, h, T0, 10, step1)
    # 90 s with no .sh child, but a descendant of the daemon that names the job dir
    t = _run(ag, h, t, 90, ps(DAEMON, (300, 100, 50, "0:05.00",
                                       "/usr/bin/xcrun simctl spawn %s/build/App" % DIR)))
    t = _run(ag, h, t, 90, ps(DAEMON))                      # 90 s of nothing
    t = _run(ag, h, t, 5, ps(DAEMON, (400, 100, 2, "0:00.01", SH % (DIR, 2)),
                             (401, 400, 80, "0:01.00", "swift test")))
    _run(ag, h, t, 130, ps(DAEMON))                         # then it ends
    jobs = _jobs(tmp_path)
    assert len(jobs) == 1
    j = jobs[0]
    assert j["kind"] == "ci" and j["key"] == DIR and j["gaps"] > 0
    assert j["identity"]["repository"] == "operator/eunomia"
    # whole-tree maximum at one tick: tick 3 is 2+253+200, tick 6 is 2+100+640 = 742
    assert j["peak_rss_bytes"] == 742 * 1024 * 1024
    assert j["peak_rss_bytes"] < (253 + 640 + 2) * 1024 * 1024      # not each process's own peak
    assert j["host"] == "cihost" and j["agent_version"] == fu.file_sha256(BIN / "fleet-usage")
    assert j["cpu_seconds"] > 0
    assert "cmd" not in json.dumps(j) and DIR in j["key"]


def test_cpu_is_the_sum_of_each_pids_largest_cumulative_time(fu, tmp_path):
    ag, h = _agent(fu, tmp_path, None)
    root = "/x/bin/orchestrator operator/eunomia plans/0001-a.md lease-1"
    t = _run(ag, h, T0, 3, lambda i: ps((10, 1, 5, "0:%02d.50" % (i + 1), root),
                                        (11, 10, 5, "1:00.00", "claude -p")))
    _run(ag, h, t, 130, "")
    (j,) = _jobs(tmp_path)
    assert j["cpu_seconds"] == pytest.approx(3.5 + 60.0)


# --- 2. finding and keying each kind ----------------------------------------

def _roots(fu, text):
    return {(k, b): ident for k, b, ident in
            (r for r in (fu.classify_root(p) for p in fu.parse_ps(text)) if r)}


def test_each_kind_is_found_from_argv_and_keyed_as_the_plan_says(fu):
    text = ps(
        (10, 1, 1, "0:01.00", "/Users/operator/.local/share/pins/eunomia/bin/orchestrator "
                              "operator/eunomia plans/0269-x.md lease-a"),
        (11, 1, 1, "0:01.00", "python3 /pins/eunomia/bin/orchestrator --resume operator/eunomia "
                              "plans/0270-y.md lease-b"),
        (12, 1, 1, "0:01.00", "/pins/eunomia/bin/orchestrator --ready"),
        (20, 1, 1, "0:01.00", "python3 /home/agent/dispatch-review.py operator/eunomia 42 "
                              "--post --model claude-fable-5-2"),
        (30, 1, 1, "0:01.00", "python3 /pins/eunomia/bin/fleet-lane operator/eunomia 0269-x "
                              "--sha abcdef1234567 --runner codex-a"),
        (31, 1, 1, "0:01.00", "python3 /pins/eunomia/bin/fleet-lane operator/eunomia 0269-x "
                              "--sha abcdef1234567 --runner antigravity-b"),
        (40, 1, 1, "0:01.00", "claude -p orchestrator operator/x y.md z"))
    r = _roots(fu, text)
    assert r[("orchestrator", "lease-a")] == {"repo": "operator/eunomia", "plan_id": "0269-x"}
    assert r[("orchestrator", "lease-b")]["plan_id"] == "0270-y"       # --resume
    assert ("orchestrator", "--ready") not in r
    assert r[("review", "operator/eunomia#42:20")] == {
        "repo": "operator/eunomia", "pr": 42, "model": "claude-fable-5-2"}
    lanes = [k for k in r if k[0] == "lane"]
    assert len(lanes) == 2           # one plan, one sha, two runners: two jobs
    assert {r[k]["runner"] for k in lanes} == {"codex-a", "antigravity-b"}
    assert len(r) == 5               # the --ready probe and the `claude -p` prompt are not jobs


def test_a_review_below_an_orchestrator_is_counted_in_the_review_only(fu):
    snap = fu.Snapshot(fu.parse_ps(ps(
        (10, 1, 10, "0:01.00", "/p/bin/orchestrator operator/eunomia plans/0269-x.md lease-a"),
        (11, 10, 234, "0:09.00", "claude -p --output-format stream-json"),
        (12, 10, 5, "0:01.00", "python3 /a/dispatch-review.py operator/eunomia 7 --model m1"),
        (13, 12, 253, "0:20.00", "claude -p --model m1"))))
    g = snap.groups()
    orch = g[("orchestrator", "lease-a")]["procs"]
    rev = g[("review", "operator/eunomia#7:12")]["procs"]
    assert sorted(p.pid for p in orch) == [10, 11]
    assert sorted(p.pid for p in rev) == [12, 13]


def test_a_token_planted_in_argv_never_reaches_a_written_file(fu, tmp_path):
    ag, h = _agent(fu, tmp_path, None)
    cmds = [
        "/p/bin/orchestrator operator/eunomia plans/0269-x.md lease-a --token " + TOKEN,
        "python3 /a/dispatch-review.py operator/eunomia 7 --api-key=" + TOKEN + " --model m1",
        "python3 /p/bin/fleet-lane operator/eunomia 0269-x --sha abcdef1234567 --note " + TOKEN,
        "claude -p --token " + TOKEN,
    ]
    rows = [(10 + i, 1, 5, "0:01.00", c) for i, c in enumerate(cmds)]
    rows.append((100, 1, 40, "0:30.00", "/opt/homebrew/bin/forgejo-runner daemon"))
    rows.append((50, 100, 5, "0:01.00", "bash -e %s/act/workflow/1.sh --token %s" % (DIR, TOKEN)))
    t = _run(ag, h, T0, 5, ps(*rows))
    ag.save_state(t)
    _run(ag, h, t, 130, "")
    assert len(_jobs(tmp_path)) == 4      # orchestrator, review, lane, ci
    for f in (tmp_path / "state").iterdir():
        assert TOKEN not in f.read_text(errors="replace"), f.name


def test_a_credential_shaped_value_in_a_keyed_position_is_dropped(fu):
    r = fu.classify_root(fu.parse_ps(ps((10, 1, 1, "0:01.00",
        "python3 /p/bin/fleet-lane operator/eunomia 0269-x --sha abcdef1234567 --runner " + TOKEN)))[0])
    assert r[2]["runner"] == ""


# --- 3. exactly once across a restart ---------------------------------------

def test_a_job_is_written_after_120s_and_a_restart_writes_the_same_id_which_ingest_keeps_once(
        fu, tmp_path, monkeypatch):
    ag, h = _agent(fu, tmp_path, None)
    root = "/p/bin/orchestrator operator/eunomia plans/0269-x.md lease-a"
    t = _run(ag, h, T0, 5, ps((10, 1, 5, "0:01.00", root)))
    stale = (tmp_path / "state" / "state.json").read_text()      # saved while the job ran
    t = _run(ag, h, t, 100, "")
    assert _jobs(tmp_path) == []                                 # not yet: under 120 s
    t = _run(ag, h, t, 25, "")
    assert len(_jobs(tmp_path)) == 1
    # crash between the append and the state save: the old state comes back
    (tmp_path / "state" / "state.json").write_text(stale)
    ag2, h2 = _agent(fu, tmp_path, None)
    ag2.load_state()
    h2["procs"] = ""
    ag2.step(t + 1)
    jobs = _jobs(tmp_path)
    assert len(jobs) == 2 and jobs[0]["job_id"] == jobs[1]["job_id"]
    # ... and ingest keeps one row
    collect = _load("fleet-collect")
    mirror = tmp_path / "fleet" / "usage" / "opshost"
    mirror.mkdir(parents=True)
    for f in (tmp_path / "state").glob("jobs-*.jsonl"):
        (mirror / f.name).write_bytes(f.read_bytes())
    monkeypatch.setattr(collect, "FLEET_DIR", tmp_path / "fleet")
    con = sqlite3.connect(":memory:")
    con.executescript(collect.SCHEMA)
    assert collect._sync_usage(con, {}) == 0
    assert con.execute("SELECT COUNT(*) FROM job_usage").fetchone()[0] == 1


def test_a_failed_ps_never_closes_a_job(fu, tmp_path):
    ag, h = _agent(fu, tmp_path, None)
    root = "/p/bin/orchestrator operator/eunomia plans/0269-x.md lease-a"
    t = _run(ag, h, T0, 3, ps((10, 1, 5, "0:01.00", root)))
    h["procs"] = None
    for i in range(300):
        ag.step(t + i)
    assert _jobs(tmp_path) == [] and ag.ps_failures == 300


# --- 4. an unreadable event.json -------------------------------------------

def test_an_unreadable_event_json_still_gives_a_measured_job(fu, tmp_path):
    ag = fu.Agent("buildhost", state_dir=tmp_path / "state", probes={}, platform="darwin",
                  mem_fn=lambda: (1, 1), loadavg_fn=lambda: (0, 0, 0), exec_fn=lambda: None,
                  agent_path=BIN / "fleet-usage",
                  ps_fn=lambda: fu.parse_ps(ps(
                      (100, 1, 40, "0:30.00", "/usr/local/bin/forgejo-runner daemon -c /Users/ci/c/config-ci.yaml"),
                      (200, 100, 70, "0:01.00",
                       "bash -e /Users/ci/agent/runner-ci/work/00ff00ff00ff00ff/act/workflow/1.sh"))))
    for i in range(3):
        ag.step(T0 + i)
    ag.ps_fn = lambda: fu.parse_ps(ps(DAEMON))
    for i in range(125):
        ag.step(T0 + 3 + i)
    (j,) = _jobs(tmp_path)
    assert j["identity"]["repository"] == "" and j["identity"]["head_sha"] == ""
    assert j["identity_note"] == "event.json unreadable"
    assert j["identity"]["runner_kind"] == "ci" and j["peak_rss_bytes"] == (40 * 0 + 70 * 1024 * 1024)


def test_event_json_yields_the_repository_and_head_sha(fu, tmp_path):
    d = tmp_path / "job"
    (d / "act" / "workflow").mkdir(parents=True)
    (d / "act" / "workflow" / "event.json").write_text(json.dumps(
        {"repository": {"full_name": "operator/eunomia"},
         "pull_request": {"head": {"sha": "b" * 40}}, "title": "ignored"}))
    assert fu.read_event_json(str(d)) == (
        {"repository": "operator/eunomia", "head_sha": "b" * 40}, "")
    (d / "act" / "workflow" / "event.json").write_text("{not json")
    assert fu.read_event_json(str(d))[1] == "event.json unreadable"


# --- 5. a hung probe does not stall the loop ---------------------------------

def test_a_hung_probe_is_recorded_as_a_timeout_and_the_loop_keeps_its_rhythm(fu, tmp_path):
    release = threading.Event()
    ag, h = _agent(fu, tmp_path, None, probes={
        "simctl": lambda: release.wait(30),
        "ollama": lambda: [{"name": "gemma4:31b", "size": 22740111195}]},
        probe_timeout=0.4)
    try:
        longest, beats = 0.0, []
        end = time.time() + 1.0
        while time.time() < end:
            t0 = time.time()
            ag.step(t0)
            longest = max(longest, time.time() - t0)
            beats.append((tmp_path / "state" / "heartbeat").stat().st_mtime)
            time.sleep(0.05)
        # A step that waited on the hung probe would take its 30 s, not the
        # fraction of a second a loaded host needs.
        assert longest < 1.0
        assert beats[-1] > beats[0] and len(beats) >= 4
        lines = [json.loads(l) for f in (tmp_path / "state").glob("hosts-*.jsonl")
                 for l in f.read_text().splitlines()]
        assert len(lines) == 1
        assert lines[0]["probe_status"] == {"simctl": "timeout", "ollama": "ok"}
        assert lines[0]["sims_booted"] is None
        assert lines[0]["models"] == [{"name": "gemma4:31b", "size": 22740111195}]
        assert lines[0]["mem_used_bytes"] == 8 * 10**9 and lines[0]["load1"] == 1.0
    finally:
        release.set()


def _wait_for_host_line(ag, tmp_path, now):
    """The memory and load readings run in a worker; step until the line lands."""
    for i in range(200):
        found = list((tmp_path / "state").glob("hosts-*.jsonl"))
        if found:
            return found[0]
        time.sleep(0.01)
        ag.step(now)
    raise AssertionError("no host line was written")


def test_the_host_line_names_colima_and_the_minute(fu, tmp_path):
    ag, h = _agent(fu, tmp_path, None)
    h["procs"] = ps((5, 1, 7000, "9:00.00",
                     "/opt/homebrew/bin/colima daemon start"),
                    (6, 1, 7500, "9:00.00",
                     "/usr/bin/qemu-system-aarch64 -name colima"))
    ag.step(T0 + 30)
    f = _wait_for_host_line(ag, tmp_path, T0 + 30)
    line = json.loads(f.read_text())
    assert line["minute"].endswith("Z") and line["colima_vm_rss_bytes"] == 7500 * 1024 * 1024


# --- the agent only reads ----------------------------------------------------

def test_the_agent_code_never_signals_or_reprioritises_a_process():
    src = (BIN / "fleet-usage").read_text()
    for banned in ("os.kill", "killpg", ".terminate(", "setpriority", "os.nice", "os.setpgid"):
        assert banned not in src, banned


def test_the_agent_re_executes_itself_when_its_file_changes(fu, tmp_path):
    copy = tmp_path / "agent"
    copy.write_bytes((BIN / "fleet-usage").read_bytes())
    calls = []
    ag = fu.Agent("cihost", state_dir=tmp_path / "state", probes={}, platform="darwin",
                  ps_fn=lambda: [], mem_fn=lambda: (1, 1), loadavg_fn=lambda: (0, 0, 0),
                  exec_fn=lambda: calls.append(1), agent_path=copy)
    ag.step(T0)
    ag.step(T0 + 20)
    assert calls == []
    copy.write_bytes(copy.read_bytes() + b"\n# new\n")
    ag.step(T0 + 40)
    assert calls == [1]


def test_files_older_than_14_days_are_deleted_and_remembered(fu, tmp_path):
    ag, h = _agent(fu, tmp_path, None)
    d = tmp_path / "state"
    d.mkdir()
    old, new = fu.day_of(T0 - 15 * 86400), fu.day_of(T0 - 13 * 86400)
    (d / ("jobs-%s.jsonl" % old)).write_text("x\n")
    (d / ("hosts-%s.jsonl" % new)).write_text("x\n")
    ag.step(T0)
    assert not (d / ("jobs-%s.jsonl" % old)).exists()
    assert (d / ("hosts-%s.jsonl" % new)).exists()
    assert json.loads((d / "pruned.json").read_text()) == [{"name": "jobs-%s.jsonl" % old, "size": 2}]


# --- fake ssh, for the pull and the install ---------------------------------

FAKE_SSH = """#!/bin/sh
host=""; cmd=""
for a in "$@"; do host="$cmd"; cmd="$a"; done
echo "$host :: $*" | tr '\n' ' ' >> "$FAKE_SSH_LOG"; echo >> "$FAKE_SSH_LOG"
case "$host" in
  down) exit 255 ;;
  hung) sleep 20 ;;
esac
mkdir -p "$FAKE_HOMES/$host"
tee "$FAKE_SSH_STDIN" | HOME="$FAKE_HOMES/$host" exec sh -c "$cmd"
"""


@pytest.fixture
def world(fu, tmp_path, monkeypatch):
    bindir = tmp_path / "stubs"
    bindir.mkdir()
    ssh = bindir / "ssh"
    ssh.write_text(FAKE_SSH)
    ssh.chmod(0o755)
    (bindir / "python3").symlink_to(sys.executable)
    monkeypatch.setenv("PATH", "%s:%s" % (bindir, os.environ["PATH"]))
    monkeypatch.setenv("FAKE_SSH_LOG", str(tmp_path / "ssh.log"))
    monkeypatch.setenv("FAKE_SSH_STDIN", str(tmp_path / "ssh.stdin"))
    monkeypatch.setenv("FAKE_HOMES", str(tmp_path / "homes"))
    monkeypatch.setattr(fu, "SSH", str(ssh))
    (tmp_path / "ssh.log").write_text("")
    # never the real hosts.conf, fleet.db or limits file (plan 0287)
    conf = tmp_path / "hosts.conf"
    conf.write_text("host: opshost sims=3\nhost: buildhost xcode=2 ci=4 ci-linux=2 sims=3\n"
                    "host: gpuhost ci-linux=2\n")
    monkeypatch.setenv("FLEET_HOSTS_CONF", str(conf))
    (tmp_path / "fleet").mkdir()
    monkeypatch.setenv("FLEET_DB", str(tmp_path / "fleet" / "fleet.db"))
    monkeypatch.setenv("EUNOMIA_FLEET_DIR", str(tmp_path / "fleet"))
    monkeypatch.setattr(fu, "LOCAL_LIMITS", tmp_path / "opshost-limits" / "limits.json")

    class W:
        mirror = tmp_path / "usage"
        log = tmp_path / "ssh.log"
        stdin = tmp_path / "ssh.stdin"

        @staticmethod
        def home(host):
            return tmp_path / "homes" / host

        @classmethod
        def state(cls, host):
            d = cls.home(host) / ".local" / "state" / "fleet-usage"
            d.mkdir(parents=True, exist_ok=True)
            return d

        @classmethod
        def installed(cls, host):
            return cls.home(host) / ".local" / "share" / "fleet-usage" / "fleet-usage"

        @classmethod
        def limits_file(cls, host):
            return cls.home(host) / ".local" / "state" / "fleet-limits" / "limits.json"

        @classmethod
        def beat(cls, host, age=0):
            p = cls.state(host) / "heartbeat"
            p.write_text("x\n")
            os.utime(p, (time.time() - age, time.time() - age))

        @classmethod
        def cycle(cls, hosts, **kw):
            return fu.pull_cycle(hosts, cls.mirror, now=kw.pop("now", T0 + 600),
                                 pin_path=BIN / "fleet-usage", **kw)
    return W


def _dayfile(state, kind, day, n):
    """n valid lines of the kind, so a file that reaches ingest also parses there."""
    def line(i):
        if kind == "jobs":
            return {"job_id": "%s-%s-%d" % (state.parent.parent.parent.parent.name, day, i),
                    "host": "h", "kind": "orchestrator", "key": "lease-%d" % i,
                    "identity": {"repo": "operator/eunomia", "plan_id": "x"}, "identity_note": "",
                    "first_seen": "2026-12-06T10:00:00Z", "last_seen": "2026-12-06T10:01:00Z",
                    "peak_rss_bytes": 1, "cpu_seconds": 1.0, "ticks": 1, "gaps": 0,
                    "agent_version": "v"}
        return {"host": "h", "minute": "2026-12-06T10:%02dZ" % i, "mem_used_bytes": 1}
    p = state / ("%s-%s.jsonl" % (kind, day))
    p.write_text("".join(json.dumps(line(i)) + "\n" for i in range(n)))
    return p


# --- 6. the pull -------------------------------------------------------------

def test_the_pull_is_one_ssh_per_host_without_a_master_and_fetches_every_longer_file(fu, world):
    st = world.state("buildhost")
    world.beat("buildhost")
    days = ["20261201", "20261203", "20261206"]                  # one is five days old
    for d in days:
        _dayfile(st, "jobs", d, 3)
        _dayfile(st, "hosts", d, 5)
    # a partial copy already in the mirror: only the missing tail is fetched
    (world.mirror / "buildhost").mkdir(parents=True)
    first = (st / "hosts-20261206.jsonl").read_bytes().splitlines(True)[:2]
    (world.mirror / "buildhost" / "hosts-20261206.jsonl").write_bytes(b"".join(first))
    (lines,) = [world.cycle(["buildhost"])]
    assert lines[0]["status"] == "ok"
    calls = world.log.read_text().splitlines()
    assert len(calls) == 1
    for opt in ("BatchMode=yes", "ControlMaster=no", "ControlPath=none"):
        assert opt in calls[0]
    for d in days:
        for k in ("jobs", "hosts"):
            name = "%s-%s.jsonl" % (k, d)
            assert (world.mirror / "buildhost" / name).read_bytes() == (st / name).read_bytes()
    sizes = {p.name: p.stat().st_size for p in (world.mirror / "buildhost").iterdir()}
    world.cycle(["buildhost"], now=T0 + 660)                        # unchanged host files
    assert {p.name: p.stat().st_size for p in (world.mirror / "buildhost").iterdir()} == sizes
    assert len(world.log.read_text().splitlines()) == 2          # still one ssh per cycle


def test_the_pull_takes_whole_lines_only(fu, world):
    st = world.state("buildhost")
    world.beat("buildhost")
    (st / "hosts-20261206.jsonl").write_bytes(b'{"a": 1}\n{"b"')
    world.cycle(["buildhost"])
    assert (world.mirror / "buildhost" / "hosts-20261206.jsonl").read_bytes() == b'{"a": 1}\n'


def test_opshost_is_read_without_ssh(fu, world, monkeypatch, tmp_path):
    monkeypatch.setattr(fu, "STATE_DIR", tmp_path / "opshost-state")
    monkeypatch.setattr(fu, "INSTALLED", tmp_path / "opshost-installed")
    (tmp_path / "opshost-state").mkdir()
    _dayfile(tmp_path / "opshost-state", "jobs", "20261206", 2)
    (tmp_path / "opshost-state" / "heartbeat").write_text("x")
    (line,) = world.cycle(["opshost"])
    assert line["status"] == "ok" and world.log.read_text() == ""
    assert (world.mirror / "opshost" / "jobs-20261206.jsonl").exists()


# --- 7. failures are recorded ------------------------------------------------

def test_failures_get_their_own_status_and_reach_usage_pull_without_closing_a_job(
        fu, world, monkeypatch, tmp_path):
    world.beat("buildhost")
    world.beat("cihost", age=600)                                # a stopped agent
    world.state("gpuhost")
    (world.state("gpuhost") / "pruned.json").write_text(json.dumps(["jobs-20261120.jsonl"]))
    world.beat("gpuhost")
    _dayfile(world.state("buildhost"), "jobs", "20261206", 1)
    lines = world.cycle(["buildhost", "cihost", "gpuhost", "down", "hung"], timeout=2)
    by = {l["host"]: l for l in lines}
    assert by["buildhost"]["status"] == "ok"
    assert by["cihost"]["status"] == "agent-not-running"
    assert by["gpuhost"]["status"] == "gap" and "jobs-20261120.jsonl" in by["gpuhost"]["detail"]
    assert by["down"]["status"] == "unreachable"
    assert by["hung"]["status"] == "unreachable" and "timed out" in by["hung"]["detail"]
    again = {l["host"]: l for l in world.cycle(["gpuhost"], now=T0 + 660)}
    assert again["gpuhost"]["status"] == "ok"                     # a gap is reported once
    # into usage_pull; the job already ingested is untouched
    collect = _load("fleet-collect")
    monkeypatch.setattr(collect, "FLEET_DIR", world.mirror.parent)
    con = sqlite3.connect(":memory:")
    con.executescript(collect.SCHEMA)
    assert collect._sync_usage(con, {}) == 0
    got = {(h, s) for h, s in con.execute("SELECT host, status FROM usage_pull")}
    assert {("cihost", "agent-not-running"), ("gpuhost", "gap"), ("down", "unreachable"),
            ("hung", "unreachable"), ("buildhost", "ok")} <= got
    assert con.execute("SELECT COUNT(*) FROM job_usage").fetchone()[0] == 1   # the pulls' job is intact


# --- 8. self-update ----------------------------------------------------------

def test_a_differing_agent_sha_sends_the_new_file_and_a_matching_one_sends_zero(fu, world):
    world.beat("buildhost")
    inst = world.installed("buildhost")
    inst.parent.mkdir(parents=True)
    inst.write_text("old agent\n")
    inst.chmod(0o644)
    old_sha = fu.file_sha256(inst)
    sp = world.mirror / "pull-state.json"
    world.mirror.mkdir(parents=True)
    sp.write_text(json.dumps({"agent_sha": {"buildhost": old_sha}}))
    world.cycle(["buildhost"])
    pin = (BIN / "fleet-usage").read_bytes()
    sent = world.stdin.read_bytes()
    head, _, body = sent.partition(b"\n")
    body = body[:len(pin)]
    assert head.split()[0] == str(len(pin)).encode() and body == pin
    assert inst.read_bytes() == pin and stat.S_IMODE(inst.stat().st_mode) == 0o755
    assert fu.file_sha256(inst) == head.split()[1].decode()
    world.cycle(["buildhost"], now=T0 + 660)
    assert world.stdin.read_bytes() == b"0\nlimits 0\n"


def test_a_host_with_no_installed_agent_is_never_sent_one(fu, world):
    world.beat("buildhost")
    world.cycle(["buildhost"])
    assert world.stdin.read_bytes().startswith(b"0\nlimits ")    # no agent block
    assert not world.installed("buildhost").exists()


def _remote(fu, tmp_path, stdin, installed):
    state = tmp_path / "rstate"
    state.mkdir(exist_ok=True)
    r = subprocess.run([sys.executable, "-c", fu.REMOTE_PULL_SCRIPT, str(state), str(installed),
                        "{}", "1000", str(tmp_path / "limits.json")], input=stdin, capture_output=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.splitlines()[0])


def test_a_truncated_or_wrong_payload_leaves_the_installed_file_alone(fu, tmp_path):
    inst = tmp_path / "bin" / "fleet-usage"
    inst.parent.mkdir()
    inst.write_text("keep me\n")
    import hashlib
    full = b"x" * 100
    sha = hashlib.sha256(full).hexdigest().encode()
    assert _remote(fu, tmp_path, b"100 " + sha + b"\n" + full[:40], inst)["update"] == "short-read"
    assert _remote(fu, tmp_path, b"100 " + b"0" * 64 + b"\n" + full, inst)["update"] == "bad-sha"
    assert inst.read_text() == "keep me\n"
    assert _remote(fu, tmp_path, b"100 " + sha + b"\n" + full, inst)["update"] == "installed"
    assert inst.read_bytes() == full and stat.S_IMODE(inst.stat().st_mode) == 0o755


# --- 9. the limits file (plan 0287) -------------------------------------------

def _owner_set(tmp_path, host, key, n):
    env = dict(os.environ, FLEET_DB=str(tmp_path / "fleet" / "fleet.db"),
               EUNOMIA_FLEET_DIR=str(tmp_path / "fleet"))
    r = subprocess.run([sys.executable, str(BIN / "fleet-hosts"), "set", host, key, str(n)],
                       env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def _limits_block(stdin):
    return stdin.split(b"limits ", 1)[1]


def test_the_document_names_the_host_all_four_keys_the_revision_and_the_owner_source(
        fu, world, tmp_path):
    world.beat("buildhost")
    _owner_set(tmp_path, "buildhost", "ci", 6)
    (line,) = world.cycle(["buildhost"])
    assert line["limits"] == "sent"
    raw = world.limits_file("buildhost").read_bytes()
    doc = json.loads(raw)
    assert doc["format"] == 1 and doc["host"] == "buildhost"
    assert doc["limits"] == {"ci": 6, "ci-linux": 2, "sims": 3, "xcode": 2}
    assert doc["revision"] == fu.limits_revision(doc["limits"])
    assert doc["sources"]["ci"] == "owner" and doc["sources"]["sims"] == "hosts.conf"
    assert fu.check_limits_document(raw, "buildhost") == (doc["limits"], None)
    assert stat.S_IMODE(world.limits_file("buildhost").stat().st_mode) == 0o644
    assert stat.S_IMODE(world.limits_file("buildhost").parent.stat().st_mode) == 0o755


def test_an_unchanged_revision_sends_limits_0_and_a_change_sends_the_block(fu, world, tmp_path):
    world.beat("buildhost")
    world.cycle(["buildhost"])
    first = world.limits_file("buildhost").read_bytes()
    (line,) = world.cycle(["buildhost"], now=T0 + 660)
    assert line["limits"] == "unchanged"
    assert world.stdin.read_bytes().endswith(b"limits 0\n")
    assert world.limits_file("buildhost").read_bytes() == first          # nothing written
    _owner_set(tmp_path, "buildhost", "xcode", 1)
    (line,) = world.cycle(["buildhost"], now=T0 + 720)
    assert line["limits"] == "sent"
    assert b"limits %d " % len(_limits_block(world.stdin.read_bytes()).split(b"\n", 1)[1]) \
        in world.stdin.read_bytes()
    doc = json.loads(world.limits_file("buildhost").read_bytes())
    assert doc["limits"]["xcode"] == 1
    assert doc["revision"] == fu.limits_revision(doc["limits"])


def test_a_file_deleted_on_the_host_is_sent_again_on_the_next_cycle(fu, world):
    world.beat("buildhost")
    world.cycle(["buildhost"])
    world.limits_file("buildhost").unlink()
    (line,) = world.cycle(["buildhost"], now=T0 + 660)
    assert line["limits"] == "error"
    (line,) = world.cycle(["buildhost"], now=T0 + 720)
    assert line["limits"] == "sent" and world.limits_file("buildhost").exists()


def test_the_host_script_writes_through_a_rename_and_a_truncated_block_keeps_the_old_file(
        fu, tmp_path):
    state = tmp_path / "rstate"
    state.mkdir()
    dest = tmp_path / "lim" / "limits.json"

    def run(stdin):
        r = subprocess.run([sys.executable, "-c", fu.REMOTE_PULL_SCRIPT, str(state),
                            str(tmp_path / "inst"), "{}", "1000", str(dest)],
                           input=stdin, capture_output=True, timeout=30)
        assert r.returncode == 0, r.stderr
        return json.loads(r.stdout.splitlines()[0])

    def block(limits):
        doc = json.dumps({"format": 1, "host": "h", "written_at": "x",
                          "revision": fu.limits_revision(limits), "limits": limits,
                          "sources": {}}).encode()
        return doc, b"0\nlimits %d %s\n" % (len(doc), hashlib.sha256(doc).hexdigest().encode()) + doc
    old = {"ci": 1, "ci-linux": 1, "sims": 1, "xcode": 1}
    new = {"ci": 2, "ci-linux": 2, "sims": 2, "xcode": 2}
    doc_old, stdin_old = block(old)
    assert run(stdin_old)["limits"] == "written"
    assert dest.read_bytes() == doc_old
    doc_new, stdin_new = block(new)
    assert run(stdin_new[:-20])["limits"] == "short-read"
    assert dest.read_bytes() == doc_old
    bad = stdin_new.replace(b"limits %d " % len(doc_new), b"limits %d " % len(doc_new), 1)
    assert run(bad[:-1] + b"X")["limits"] == "bad-sha"
    assert dest.read_bytes() == doc_old
    assert [p.name for p in dest.parent.iterdir()] == ["limits.json"]      # no temp left over
    hdr = run(stdin_new)
    assert hdr["limits"] == "written" and hdr["limits_rev"] == fu.limits_revision(new)
    assert dest.read_bytes() == doc_new
    src = fu.REMOTE_PULL_SCRIPT
    assert "mkstemp" in src and "os.replace(tmp, limits_path)" in src


def test_cihost_has_no_row_so_it_gets_no_file_and_says_no_row(fu, world):
    world.beat("cihost")
    pre = world.limits_file("cihost")
    pre.parent.mkdir(parents=True)
    pre.write_text("what the applier last had\n")
    (line,) = world.cycle(["cihost"])
    assert line["limits"] == "no-row"
    assert pre.read_text() == "what the applier last had\n"
    assert world.stdin.read_bytes().endswith(b"limits 0\n")


def test_unreadable_values_send_nothing_and_say_error(fu, world, monkeypatch, tmp_path):
    monkeypatch.setenv("FLEET_HOSTS_CONF", str(tmp_path / "missing.conf"))
    world.beat("buildhost")
    (line,) = world.cycle(["buildhost"])
    assert line["limits"] == "error" and not world.limits_file("buildhost").exists()
    assert world.stdin.read_bytes().endswith(b"limits 0\n")


def test_opshost_gets_its_own_file_without_ssh(fu, world, monkeypatch, tmp_path):
    monkeypatch.setattr(fu, "STATE_DIR", tmp_path / "opshost-state")
    monkeypatch.setattr(fu, "INSTALLED", tmp_path / "opshost-installed")
    (tmp_path / "opshost-state").mkdir()
    (line,) = world.cycle(["opshost"])
    assert line["limits"] == "sent" and world.log.read_text() == ""
    doc = json.loads(fu.LOCAL_LIMITS.read_bytes())
    assert doc["host"] == "opshost" and doc["limits"]["sims"] == 3


def test_one_ssh_per_host_per_cycle_with_the_limits_block(fu, world):
    world.beat("buildhost")
    world.cycle(["buildhost"])
    assert b"limits " in world.stdin.read_bytes()
    assert len(world.log.read_text().splitlines()) == 1


def test_a_reader_refuses_each_bad_document(fu):
    limits = {"ci": 4, "ci-linux": 2, "sims": 3, "xcode": 2}

    def doc(**over):
        d = {"format": 1, "host": "buildhost", "written_at": "x",
             "revision": fu.limits_revision(limits), "limits": dict(limits), "sources": {}}
        d.update(over)
        return json.dumps(d)
    assert fu.check_limits_document(doc(), "buildhost") == (limits, None)
    assert fu.check_limits_document("[1]", "buildhost")[0] is None
    assert fu.check_limits_document("{", "buildhost")[0] is None
    assert fu.check_limits_document(doc(format=2), "buildhost")[0] is None
    assert fu.check_limits_document(doc(format=True), "buildhost")[0] is None
    assert fu.check_limits_document(doc(), "gpuhost")[0] is None
    assert fu.check_limits_document(doc(limits={"ci": 4, "ci-linux": 2, "sims": 3}),
                                    "buildhost")[0] is None
    assert fu.check_limits_document(doc(limits={**limits, "extra": 1}), "buildhost")[0] is None
    big = {**limits, "ci": 65}
    assert fu.check_limits_document(doc(limits=big, revision=fu.limits_revision(big)),
                                    "buildhost")[0] is None
    assert fu.check_limits_document(doc(revision="0" * 64), "buildhost")[0] is None


# --- 10. the report ----------------------------------------------------------

def _usage_db(tmp_path):
    collect = _load("fleet-collect")
    path = tmp_path / "fleet.db"
    con = sqlite3.connect(path)
    con.executescript(collect.SCHEMA)
    con.executescript(collect.USAGE_VIEW)
    return collect, con, path


def _job(con, jid, kind, mb, cpu, first, last, ident, host="buildhost"):
    con.execute("INSERT INTO job_usage VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (jid, host, kind, "k" + jid, ident.get("repository") or ident.get("repo", ""),
                 json.dumps(ident), "", first, last, mb * 10**6, cpu, 100, 0, "v", "s", first, first))


def test_report_groups_by_job_type_ranks_by_largest_peak_and_names_the_gaps(fu, tmp_path, monkeypatch, capsys):
    collect, con, path = _usage_db(tmp_path)
    now = time.time()
    t = lambda s: fu.iso(now - s)
    ci = {"repository": "operator/eunomia", "head_sha": "a" * 40, "runner_kind": "ci"}
    for i, mb in enumerate((300, 500, 400)):                     # one job type, three runs
        _job(con, "ci%d" % i, "ci", mb, 10 + i, t(3600 + i * 10), t(3500 + i * 10), ci)
    con.execute("INSERT INTO ci_task (repo, id, name, head_sha, workflow_id, run_started_at, "
                "updated_at) VALUES ('operator/eunomia', 1, 'test', ?, 'ci.yml', ?, ?)",
                ("a" * 40, t(4000), t(3000)))
    _job(con, "o1", "orchestrator", 900, 50, t(7000), t(6000),
         {"repo": "operator/eunomia", "plan_id": "0269-x"}, host="opshost")
    _job(con, "r1", "review", 250, 5, t(500), t(400),
         {"repo": "operator/eunomia", "pr": 7, "model": "m1"}, host="opshost")
    _job(con, "l1", "lane", 100, 2, t(500), t(400),
         {"repo": "operator/eunomia", "plan_id": "x", "runner": "codex-a"}, host="opshost")
    _job(con, "old", "lane", 9999, 2, t(40 * 86400), t(40 * 86400 - 5),
         {"repo": "operator/eunomia", "plan_id": "x", "runner": "codex-a"}, host="opshost")
    minute = fu.iso_minute(now - 3550)
    con.execute("INSERT INTO host_usage (host, minute, mem_used_bytes, colima_vm_rss_bytes, source, "
                "created_at, updated_at) VALUES ('buildhost', ?, 12000000000, 7500000000, 's', 'c', 'u')",
                (minute,))
    con.execute("INSERT INTO usage_pull VALUES ('buildhost', ?, 'unreachable', 'timed out', 's', 'c', 'u')",
                (fu.iso(now - 1000),))
    con.commit()
    con.close()
    monkeypatch.setenv("FLEET_DB", str(path))
    assert fu.main(["report", "--since", "7d", "--json"]) == 0
    rep = json.loads(capsys.readouterr().out)
    groups = rep["groups"]
    assert [g["max_peak_rss_bytes"] for g in groups] == sorted(
        (g["max_peak_rss_bytes"] for g in groups), reverse=True)
    assert groups[0]["kind"] == "orchestrator"
    ci_g = [g for g in groups if g["kind"] == "ci"]
    assert len(ci_g) == 1 and ci_g[0]["runs"] == 3
    assert ci_g[0]["group"]["job"] == "test" and ci_g[0]["group"]["workflow"] == "ci.yml"
    assert ci_g[0]["median_peak_rss_bytes"] == 400 * 10**6 and ci_g[0]["max_peak_rss_bytes"] == 500 * 10**6
    assert ci_g[0]["median_cpu_seconds"] == 11 and ci_g[0]["max_cpu_seconds"] == 12
    assert all(g["max_peak_rss_bytes"] != 9999 * 10**6 for g in groups)       # outside the window
    buildhost = [h for h in rep["hosts"] if h["host"] == "buildhost"][0]
    assert buildhost["busiest_minute"]["minute"] == minute
    assert buildhost["busiest_minute"]["mem_used_bytes"] == 12 * 10**9
    assert {j["kind"] for j in buildhost["busiest_minute"]["jobs"]} == {"ci"}
    assert buildhost["colima"]["vm_rss_bytes"] == 7500000000
    assert "not measured job by job" in buildhost["colima"]["note"]
    assert [p["status"] for p in buildhost["non_ok_pulls"]] == ["unreachable"]
    assert fu.main(["report", "--kind", "review"]) == 0           # the plain form renders
    out = capsys.readouterr().out
    assert "claude" not in out and "m1" in out and "lower bounds" in out


def test_report_without_the_tables_says_so(fu, tmp_path, monkeypatch, capsys):
    sqlite3.connect(tmp_path / "e.db").close()
    monkeypatch.setenv("FLEET_DB", str(tmp_path / "e.db"))
    assert fu.main(["report"]) == 1
    assert "no usage tables" in capsys.readouterr().err


# --- 11. install on fake hosts -----------------------------------------------

def _stubs(tmp_path, linger):
    d = tmp_path / "hoststubs"
    d.mkdir(exist_ok=True)
    rec = tmp_path / "calls.log"
    for name, out in (("launchctl", ""), ("systemctl", ""),
                      ("loginctl", "Linger=%s" % linger), ("sudo", "")):
        p = d / name
        p.write_text('#!/bin/sh\necho "%s $*" >> "%s"\necho "%s"\n' % (name, rec, out))
        p.chmod(0o755)
    return d, rec


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_install_writes_the_right_unit_and_runs_no_sudo(fu, world, tmp_path, monkeypatch,
                                                         capsys, platform):
    stubs, rec = _stubs(tmp_path, "no")
    monkeypatch.setenv("PATH", "%s:%s" % (stubs, os.environ["PATH"]))
    monkeypatch.setenv("FLEET_USAGE_PLATFORM", platform)
    assert fu.cmd_install(type("A", (), {"host": "gpuhost"})) == 0
    home = world.home("gpuhost")
    agent = home / ".local" / "share" / "fleet-usage" / "fleet-usage"
    assert agent.read_bytes() == (BIN / "fleet-usage").read_bytes()
    assert stat.S_IMODE(agent.stat().st_mode) == 0o755
    assert (home / ".local" / "state" / "fleet-usage").is_dir()
    calls = rec.read_text()
    assert "sudo" not in calls
    out = capsys.readouterr().out
    if platform == "darwin":
        import plistlib
        plist = home / "Library" / "LaunchAgents" / "org.eunomia.fleet-usage-agent.plist"
        d = plistlib.loads(plist.read_bytes())
        assert d["ProgramArguments"][1:] == [str(agent), "agent", "--host", "gpuhost"]
        assert d["KeepAlive"] == {"SuccessfulExit": False} and "@" not in plist.read_text()
        assert "launchctl bootstrap gui/%d %s" % (os.getuid(), plist) in calls
    else:
        unit = (home / ".config" / "systemd" / "user" / "fleet-usage-agent.service").read_text()
        assert "agent --host gpuhost" in unit and "@" not in unit
        assert "systemctl --user enable --now fleet-usage-agent.service" in calls
        assert "sudo loginctl enable-linger" in out     # printed for the owner, never run


def test_install_refuses_a_host_name_that_is_an_option(fu, capsys):
    assert fu.cmd_install(type("A", (), {"host": "-oProxyCommand=x"})) == 2


def test_install_runs_on_opshost_without_ssh(fu, world, tmp_path, monkeypatch):
    stubs, rec = _stubs(tmp_path, "yes")
    monkeypatch.setenv("PATH", "%s:%s" % (stubs, os.environ["PATH"]))
    monkeypatch.setenv("HOME", str(tmp_path / "opshost-home"))
    monkeypatch.setenv("FLEET_USAGE_PLATFORM", "darwin")
    assert fu.cmd_install(type("A", (), {"host": "opshost"})) == 0
    assert world.log.read_text() == ""
    assert (tmp_path / "opshost-home" / ".local" / "share" / "fleet-usage" / "fleet-usage").exists()


# --- the host list is read, never copied -------------------------------------

def test_the_pull_hosts_are_hosts_conf_cihost_and_the_orchestrators_ollama_hosts(fu, tmp_path, monkeypatch):
    conf = tmp_path / "hosts.conf"
    conf.write_text("host: opshost   sims=3\nhost: buildhost ci=4\n")
    monkeypatch.setenv("FLEET_HOSTS_CONF", str(conf))
    hosts = fu.pull_hosts()
    orch = _load("orchestrator")
    assert hosts[:2] == ["opshost", "buildhost"] and "cihost" in hosts
    assert set(orch.OLLAMA_HOSTS) <= set(hosts) and len(hosts) == len(set(hosts))


# --- review round 3 -----------------------------------------------------------

def test_macos_framework_python_argv_still_finds_orchestrator_review_and_lane(fu):
    py = "/Library/Frameworks/Python.framework/Versions/3.12/Resources/Python.app/Contents/MacOS/Python"
    kinds = {}
    for cmd in (py + " /x/bin/orchestrator acme/widget plans/0001-a.md lease-1",
                py + " /x/dispatch-review.py acme/widget 7 --model claude-x",
                py + " /x/bin/fleet-lane acme/widget 0001-a --sha " + "a" * 40):
        procs = fu.parse_ps("1 0 100 0:01.00 operator " + cmd)
        r = fu.classify_root(procs[0])
        kinds[cmd.split()[1].rsplit("/", 1)[-1]] = r and r[0]
    assert kinds == {"orchestrator": "orchestrator", "dispatch-review.py": "review",
                     "fleet-lane": "lane"}


def test_a_day_file_pulled_only_in_part_and_then_pruned_is_a_gap(fu, world):
    world.beat("gpuhost")
    _dayfile(world.state("gpuhost"), "jobs", "20261120", 3)
    full = (world.state("gpuhost") / "jobs-20261120.jsonl").read_bytes()
    mine = world.mirror / "gpuhost"
    mine.mkdir(parents=True, exist_ok=True)
    (mine / "jobs-20261120.jsonl").write_bytes(full[:len(full) // 2])
    (world.state("gpuhost") / "jobs-20261120.jsonl").unlink()
    (world.state("gpuhost") / "pruned.json").write_text(
        json.dumps([{"name": "jobs-20261120.jsonl", "size": len(full)}]))
    by = {l["host"]: l for l in world.cycle(["gpuhost"])}
    assert by["gpuhost"]["status"] == "gap" and "jobs-20261120.jsonl" in by["gpuhost"]["detail"]


def test_one_malformed_mirror_line_costs_that_line_not_the_file(tmp_path):
    collect = _load("fleet-collect")
    d = tmp_path / "usage" / "buildhost"
    d.mkdir(parents=True)
    f = d / "hosts-20261206.jsonl"
    good = {"host": "buildhost", "minute": "2026-12-06T10:00Z", "mem_used_bytes": 1}
    f.write_text(json.dumps(good) + "\n" + json.dumps({"host": "buildhost"}) + "\n")
    rows, err = collect.scan_usage_file(f, "hosts")
    assert err is None and len(rows) == 1


def test_the_report_does_not_claim_no_vm_when_the_process_was_merely_unrecognised(fu):
    src = (BIN / "fleet-usage").read_text()
    assert "no Colima VM seen" not in src


def test_the_report_survives_a_database_without_the_ci_view(fu, tmp_path):
    collect, con, path = _usage_db(tmp_path)
    now = time.time()
    _job(con, "j1", "orchestrator", 100, 1.0, fu.iso(now - 60), fu.iso(now - 30),
         {"repo": "operator/eunomia"})
    con.execute("DROP VIEW job_usage_ci")
    con.commit()
    con.row_factory = __import__("sqlite3").Row
    rep = fu.build_report(con, 86400)
    assert rep["groups"][0]["runs"] == 1

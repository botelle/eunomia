"""A failed critical-path read holds merges and pages from outside (plan 0301).

`bin/fleet-merge`'s check 4b / t3b reads `fleet-models` and `fleet-style`
(and, through `fleet-models`, `bin/orchestrator`). When that read fails the
PR is `Undecidable`, nothing else stops, and one page is sent by the separate
program `bin/fleet-alarm`. Fixtures come from test_fleet_merge_critical_paths.py.
"""
import json
import os
import shutil
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

import test_fleet_merge_critical_paths as cp
from test_fleet_merge_critical_paths import HEAD, REPO, v2_policy

ROOT = Path(__file__).resolve().parent.parent
TESTS = Path(__file__).resolve().parent
HOLD = "fleet-merge hold: critical-path read failed"
MARKER_STR = "LEAKMARKER0301"
REPO2 = "operator/b"
PLAN2 = "0106-b-thing"


# ------------------------------------------------------------ angelia double
class Angelia:
    def __init__(self):
        self.sends = []
        self.answer = (200, b'{"sent": 1}')
        outer = self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                outer.sends.append(json.loads(self.rfile.read(n) or b"{}"))
                code, body = outer.answer
                self.send_response(code)
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        self.srv = HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_port}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def settings(self):
        return {"FLEET_ANGELIA_URL": self.url, "FLEET_ANGELIA_APP": "app",
                "FLEET_ANGELIA_USER": "u",
                "FLEET_ANGELIA_TOKEN_CMD": "echo double-token-0301"}

    def titles(self):
        return [s["payload"]["title"] for s in self.sends]

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


@pytest.fixture
def angelia(monkeypatch):
    a = Angelia()
    for k, v in a.settings().items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("FLEET_NTFY_URL", "")
    yield a
    a.close()


# ------------------------------------------------------------------ the world
class Multi:
    """One fake forge per repository, dispatched on the `repo` argument."""

    def __init__(self, forges):
        self.forges = forges

    def get_user(self):
        return next(iter(self.forges.values())).get_user()

    def __getattr__(self, name):
        def call(repo, *a, **kw):
            return getattr(self.forges[repo], name)(repo, *a, **kw)
        return call


def _second_repo(tmp_path):
    f = cp.FakeForge()
    own = f"plans/{PLAN2}.md"
    f.main_plans = {PLAN2: cp.plan_text("ready").replace(cp.PLAN, PLAN2)}
    f.contents = {(own, cp.BASE): f.main_plans[PLAN2],
                  (own, HEAD): cp.plan_text("done").replace(cp.PLAN, PLAN2)}
    f.pr["body"] = f"Plan: {PLAN2}\n"
    f.files = [{"filename": own}, {"filename": "api/x.py"}]
    doc = cp.findings(plan=PLAN2)
    doc["repo"] = REPO2
    cp.put_findings(tmp_path, doc, plan=PLAN2)
    cp.write_main_health(tmp_path, repo=REPO2)
    return f


def _wire(merge, forges, pages):
    multi = Multi(forges)
    merge._forge = lambda token: multi
    merge._token = lambda: ("tok", "")
    merge.autonomy = lambda repo: "autonomous"
    merge.watch.conf_repos = lambda: (list(forges), list(forges))
    merge.watch.notify = lambda title, body, label=None: pages.append((title, body)) or True
    ran = []
    real = merge._retry_pending_confirms
    merge._retry_pending_confirms = lambda *a, **k: ran.append(1) or real(*a, **k)
    return ran


@pytest.fixture
def world(tmp_path, monkeypatch, angelia):
    monkeypatch.setenv("EUNOMIA_FLEET_DIR", str(tmp_path))
    monkeypatch.setenv("FLEET_WORK_ROOT", str(tmp_path / "work"))
    n = [0]

    def make(policy=None, two=False):
        n[0] += 1
        co = cp._checkout(tmp_path / f"co{n[0]}",
                          policy or v2_policy(critical=([REPO], ["core/**"])))
        merge = cp._load(f"fleet_merge_gate_{n[0]}", co / "bin" / "fleet-merge")
        f1 = cp.FakeForge()
        f1.files = [{"filename": cp.OWN}, {"filename": "api/x.py"}]
        cp.put_findings(tmp_path, cp.findings())
        cp.write_main_health(tmp_path)
        forges = {REPO: f1}
        if two:
            forges[REPO2] = _second_repo(tmp_path)
        pages = []
        ran = _wire(merge, forges, pages)
        w = type("W", (), {})()
        w.merge, w.forges, w.pages, w.ran, w.co, w.tmp = merge, forges, pages, ran, co, tmp_path
        w.marker = tmp_path / "merge-notified" / "critical-read.pending"
        return w
    return make


def _break_load(merge, which):
    real = merge._load

    def load(name, path):
        if Path(path).name == which:
            raise SyntaxError("synthetic")
        return real(name, path)
    merge._load = load


def _break_globs(merge, exc):
    def boom(repo):
        raise exc
    merge.models.critical_globs = boom


# ------------------------------------------------------------- D1: _critical_hit
@pytest.mark.parametrize("which", ["fleet-models", "fleet-style"])
def test_a_failed_load_is_undecidable(world, which):
    w = world()
    _break_load(w.merge, which)
    with pytest.raises(w.merge.Undecidable):
        w.merge._critical_hit(REPO, [{"filename": "api/x.py"}])


@pytest.mark.parametrize("exc", [SyntaxError("x"), ImportError("x"), RuntimeError("x"), None])
def test_a_failed_critical_globs_is_undecidable(world, exc):
    w = world()
    _break_globs(w.merge, exc or w.merge.models.PolicyRefused("x"))
    with pytest.raises(w.merge.Undecidable):
        w.merge._critical_hit(REPO, [{"filename": "api/x.py"}])


def test_a_failed_match_is_undecidable(world):
    w = world()

    def boom(*a):
        raise ValueError("x")
    w.merge.style.match = boom
    with pytest.raises(w.merge.Undecidable):
        w.merge._critical_hit(REPO, [{"filename": "core/x.py"}])


def test_fleet_merge_loads_with_both_readers_raising(tmp_path):
    co = tmp_path / "co"
    shutil.copytree(ROOT / "bin", co / "bin", ignore=shutil.ignore_patterns("__pycache__"))
    for n in ("fleet-models", "fleet-style"):
        (co / "bin" / n).write_text("def (:\n")
    cp._load("fleet_merge_broken_readers", co / "bin" / "fleet-merge")


def test_the_readers_are_loaded_once_per_process(world):
    w = world()
    calls = []
    real = w.merge._load
    w.merge._load = lambda name, path: calls.append(Path(path).name) or real(name, path)
    for _ in range(3):
        w.merge._critical_hit(REPO, [{"filename": "api/x.py"}])
    assert calls == ["fleet-models", "fleet-style"]


# -------------------------------------------- a loader failure blocks only what it must
def test_a_persistent_failure_holds_both_repositories_and_nothing_else(world, angelia):
    w = world(two=True)
    _break_globs(w.merge, RuntimeError("x"))
    assert w.merge.once() == 0
    assert all(f.merges == [] for f in w.forges.values())
    cannot = [b for t, b in w.pages if t == "fleet-merge cannot decide"]
    assert len(cannot) == 2 and f"{REPO}#7" in cannot[0] and f"{REPO2}#7" in cannot[1]
    assert w.ran == [1, 1]                      # reached both repositories, retry queue ran
    assert angelia.titles() == [HOLD]
    assert w.marker.exists()
    assert w.merge.once() == 0                  # same episode: no second send
    assert angelia.titles() == [HOLD]
    # the read works again: both merge, the marker is gone
    w2 = world(two=True)
    assert w2.merge.once() == 0
    assert w2.forges[REPO].merges == [(7, HEAD)] and w2.forges[REPO2].merges == [(7, HEAD)]
    assert not w2.marker.exists()


def test_a_pr_refused_before_4b_keeps_its_own_refusal(world, capsys):
    w = world()
    _break_globs(w.merge, RuntimeError("x"))
    w.forges[REPO].pr["base"] = {"ref": "dev", "sha": cp.BASE}
    w.merge.once()
    out = capsys.readouterr().out
    assert "2 plan marker" in out and w.pages == [] and not w.marker.exists()


def test_a_working_read_after_a_failure_clears_the_marker_and_pages_again(world, angelia):
    w = world()
    good = w.merge.models.critical_globs
    _break_globs(w.merge, RuntimeError("x"))
    w.merge.once()
    assert w.marker.exists() and len(angelia.sends) == 1
    w.merge.models.critical_globs = good
    w.merge.once()
    assert not w.marker.exists()
    _break_globs(w.merge, RuntimeError("x"))
    w.forges[REPO].merges.clear()
    w.merge.once()
    assert len(angelia.sends) == 2


def test_a_failed_delivery_removes_the_marker_so_the_next_pass_sends_again(world, angelia):
    angelia.answer = (200, b'{"sent": 0}')
    w = world()
    _break_globs(w.merge, RuntimeError("x"))
    w.merge.once()
    assert not w.marker.exists() and len(angelia.sends) == 1
    w.merge.once()
    assert len(angelia.sends) == 2


def test_a_failed_delivery_is_not_retried_for_every_pr_in_the_same_pass(world, angelia):
    angelia.answer = (200, b'{"sent": 0}')
    w = world(two=True)
    _break_globs(w.merge, RuntimeError("x"))
    w.merge.once()
    assert len(angelia.sends) == 1              # two held PRs, one attempt
    w.merge.once()
    assert len(angelia.sends) == 2              # the next pass tries again


def test_the_episode_ends_on_a_working_read_even_if_no_pr_reaches_4b(world, angelia):
    w = world()
    good = w.merge.models.critical_globs
    _break_globs(w.merge, RuntimeError("x"))
    w.merge.once()
    assert w.marker.exists() and len(angelia.sends) == 1
    w.merge.models.critical_globs = good
    w.forges[REPO].pr["base"] = {"ref": "dev", "sha": cp.BASE}   # refused at check 2
    w.merge.once()
    assert not w.marker.exists()
    w.forges[REPO].pr["base"] = {"ref": "main", "sha": cp.BASE}
    _break_globs(w.merge, RuntimeError("x"))
    w.merge.once()
    assert len(angelia.sends) == 2


def test_the_recorded_page_carries_the_alarms_status(world, angelia):
    angelia.answer = (200, b'{"sent": 0}')
    w = world()
    rec = []
    w.merge.watch._record_page = lambda t, b, delivered, detail, label: rec.append((delivered, detail))
    _break_globs(w.merge, RuntimeError("x"))
    w.merge.once()
    assert rec and rec[0][0] is False
    assert "not delivered" in rec[0][1] and "sent=0" in rec[0][1]


def test_a_marker_left_by_a_process_killed_before_sending_does_not_silence_the_page(world, angelia):
    w = world()
    w.marker.parent.mkdir(parents=True, exist_ok=True)
    w.marker.write_text("")
    old = w.marker.stat().st_mtime - 3600
    os.utime(w.marker, (old, old))
    _break_globs(w.merge, RuntimeError("x"))
    w.merge.once()
    assert len(angelia.sends) == 1 and w.marker.read_text() == "sent\n"


def test_a_fresh_empty_marker_is_a_send_in_flight_and_is_left_alone(world, angelia):
    w = world()
    w.marker.parent.mkdir(parents=True, exist_ok=True)
    w.marker.write_text("")
    _break_globs(w.merge, RuntimeError("x"))
    w.merge.once()
    assert angelia.sends == []


# ----------------------------------------------------------- the repair PR
def test_the_repair_pr_is_announced_to_the_owner(world, angelia):
    w = world()
    _break_globs(w.merge, RuntimeError("x"))
    w.forges[REPO].files = [{"filename": cp.OWN}, {"filename": "bin/fleet-models"}]
    w.merge.once()
    assert w.forges[REPO].merges == []
    # sent by bin/fleet-alarm, not watch.notify: the orchestrator may be what failed
    assert not [1 for t, _ in w.pages if t == "Ready for your merge"]
    ready = [s["payload"]["body"] for s in angelia.sends
             if s["payload"]["title"] == "Ready for your merge"]
    assert len(ready) == 1 and "touches bin/fleet-models" in ready[0]
    assert "check 4b could not be read" in ready[0]
    assert not [1 for t, _ in w.pages if t == "fleet-merge cannot decide"]


def test_a_tests_pr_shape_check_with_a_failed_read_is_undecidable(world):
    w = world()
    _break_globs(w.merge, RuntimeError("x"))
    f = w.forges[REPO]
    f.files = [{"filename": "tests/lane/a.py"}]
    with pytest.raises(w.merge.Undecidable):
        w.merge._tests_pr_file_shape(Multi(w.forges), REPO, {"number": 8}, None)


# ----------------------------------------------------------------- no leaks
def test_no_message_leaks_from_a_syntax_error(world, angelia, capsys):
    w = world()
    real = w.merge._load

    def load(name, path):
        if Path(path).name == "fleet-style":
            raise SyntaxError(f"bad {MARKER_STR}", ("fleet-style", 12, 1, f"x = {MARKER_STR}"))
        return real(name, path)
    w.merge._load = load
    w.merge.once()
    out = capsys.readouterr()
    blob = json.dumps(w.pages) + json.dumps(angelia.sends) + out.out + out.err
    assert MARKER_STR not in blob and "SyntaxError" in blob


def test_no_message_leaks_from_a_policy_refusal(world, angelia, capsys):
    pol = v2_policy(critical=([REPO], ["core/**"]))
    pol["repo_groups"]["critical-group"][MARKER_STR] = 1
    w = world(pol)
    w.merge.once()
    out = capsys.readouterr()
    blob = json.dumps(w.pages) + json.dumps(angelia.sends) + out.out + out.err
    assert w.pages and MARKER_STR not in blob and "PolicyRefused" in blob


def test_a_syntax_error_diagnostic_is_class_file_and_line(world):
    w = world()
    e = SyntaxError("m", (str(w.merge.ROOT / "bin" / "orchestrator"), 7, 1, "src"))
    assert w.merge._safe_diag(e) == "SyntaxError at bin/orchestrator:7"


# ------------------------------------------- the alarm comes from another process
DRIVER = '''
import sys, importlib.machinery, importlib.util
sys.path.insert(0, {tests!r})
import test_fleet_merge_critical_paths as cp
import test_merge_gate_load_errors as t
ldr = importlib.machinery.SourceFileLoader("fm", {co!r} + "/bin/fleet-merge")
m = importlib.util.module_from_spec(importlib.util.spec_from_loader("fm", ldr))
ldr.exec_module(m)
real_notify = m.watch.notify
forges = {{t.REPO: cp.FakeForge()}}
forges[t.REPO].files = [{{"filename": cp.OWN}}, {{"filename": "api/x.py"}}]
t._wire(m, forges, [])
m.watch.notify = real_notify
orig = m._retry_pending_confirms
m._retry_pending_confirms = lambda *a, **k: print("RETRY-RAN") or orig(*a, **k)
sys.exit(m.main(["once"]))
'''


def _run_process(tmp_path, which, angelia, passes=2):
    co = tmp_path / "pco" / "co"
    if not co.exists():
        co = cp._checkout(tmp_path / "pco", v2_policy(critical=([REPO], ["core/**"])))
        (co / "bin" / which).write_text(f"# {MARKER_STR}\ndef (:\n")
    drv = tmp_path / "driver.py"
    drv.write_text(DRIVER.format(tests=str(TESTS), co=str(co)))
    env = dict(os.environ, EUNOMIA_FLEET_DIR=str(tmp_path),
               FLEET_WORK_ROOT=str(tmp_path / "work"), FLEET_NTFY_URL="", **angelia.settings())
    return [subprocess.run([sys.executable, str(drv)], env=env, capture_output=True,
                           text=True, timeout=120) for _ in range(passes)]


@pytest.mark.parametrize("which", ["orchestrator", "fleet-models", "fleet-style"])
def test_the_alarm_is_sent_by_a_process_that_does_not_load_the_failed_module(
        tmp_path, angelia, which):
    cp.put_findings(tmp_path, cp.findings())
    cp.write_main_health(tmp_path)
    outs = _run_process(tmp_path, which, angelia)
    for r in outs:
        assert r.returncode == 0, r.stderr
        assert "Traceback" not in r.stderr and "Traceback" not in r.stdout
        assert "RETRY-RAN" in r.stdout
        assert MARKER_STR not in r.stdout + r.stderr
    assert angelia.titles() == [HOLD]
    assert MARKER_STR not in json.dumps(angelia.sends)


def test_a_sent_zero_answer_leaves_no_marker_and_the_next_pass_sends_again(tmp_path, angelia):
    cp.put_findings(tmp_path, cp.findings())
    cp.write_main_health(tmp_path)
    angelia.answer = (200, b'{"sent": 0}')
    _run_process(tmp_path, "fleet-models", angelia, passes=1)
    assert not (tmp_path / "merge-notified" / "critical-read.pending").exists()
    _run_process(tmp_path, "fleet-models", angelia, passes=1)
    assert angelia.titles() == [HOLD, HOLD]


def test_enforcing_is_unchanged_and_excludes_the_alarm():
    merge = cp._load("fleet_merge_enforcing_0301", ROOT / "bin" / "fleet-merge")
    assert "bin/fleet-alarm" not in merge.ENFORCING and len(merge.ENFORCING) == 18

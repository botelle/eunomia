"""`fleet-steps follow` prints one line per step change (plan 0291).

Each test runs the command as a subprocess against a temporary fleet directory
(EUNOMIA_FLEET_DIR; there is no flag for a test). Readiness and ordering are proved by
a probe log: the command is up when the probe's own two lines come out, and a line
appended after the line under test has been read once the probe's next line comes out.
"""
import hashlib
import json
import os
import queue
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "bin" / "fleet-steps"
FIXTURE = ROOT / "tests" / "fixtures" / "fleet-steps" / "follow.jsonl"
CAL = "operator/intakeapp"
BOUND = 2.0

SCHEMA = """
CREATE TABLE pull_request (repo TEXT, number INTEGER, state TEXT, opened_at TEXT,
  closed_at TEXT, merged_at TEXT, plan_marker TEXT, intakebot_marker INTEGER, updated_at TEXT,
  PRIMARY KEY (repo, number));
CREATE TABLE plan_review_job (id TEXT PRIMARY KEY, repo TEXT, pr INTEGER, state TEXT,
  updated_at REAL);
CREATE TABLE lane_run (run_id TEXT PRIMARY KEY, repo TEXT, plan TEXT, pr INTEGER);
"""
KEYS = {"ts", "repo", "plan", "step", "state", "pull_request", "filing_pull_request"}


def iso(n):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(1796083200 + n))


class Run:
    """The command, its stdout read by a thread."""

    def __init__(self, root, *args):
        env = {**os.environ, "EUNOMIA_FLEET_DIR": str(root)}
        env.pop("FLEET_DB", None)
        env.pop("FLEET_WORK_ROOT", None)
        self.proc = subprocess.Popen([sys.executable, str(SCRIPT), "follow", *args], env=env,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.q = queue.Queue()
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self):
        for line in self.proc.stdout:
            self.q.put(line)

    def get(self, timeout=BOUND):
        try:
            return json.loads(self.q.get(timeout=timeout))
        except queue.Empty:
            return None

    def take(self, n, timeout=BOUND):
        out = []
        for _ in range(n):
            c = self.get(timeout)
            assert c is not None, f"got {out}, wanted {n}"
            out.append(c)
        return out

    def quiet(self, seconds=1.2):
        assert self.get(seconds) is None

    def stop(self):
        if self.proc.poll() is None:
            self.proc.send_signal(signal.SIGTERM)
        try:
            self.proc.wait(10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        return self.proc.returncode


class Fleet:
    def __init__(self, root):
        self.root = root
        self.logs = root / "work" / "logs"
        self.logs.mkdir(parents=True)
        self.db = root / "fleet.db"
        self.con = sqlite3.connect(self.db)
        self.con.executescript(SCHEMA)
        self.con.commit()
        self.runs = []
        self.probes = 0

    def append(self, name, *lines):
        with open(self.logs / f"{name}.log", "a") as fh:
            for ln in lines:
                fh.write(ln if ln.endswith("\n") else ln + "\n")

    def start(self, *args):
        run = Run(self.root, *args)
        self.runs.append(run)
        return run

    def ready(self, run):
        """The command is following once a log created now comes out. A log made before
        its first look is skipped as old, so a new one is made until one comes out."""
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            self.probes += 1
            self.append(f"branch--probe{self.probes}--001",
                        f"{iso(0)} start repo={CAL} plan=probe{self.probes} lease=x")
            if run.get(0.7) is not None:
                run.take(1)
                return run
        raise AssertionError("the command never started following")

    def probe(self, run):
        """Appended after the line under test: when its change arrives, that line is read."""
        self.probes += 1
        mark = f"probe{self.probes}"
        self.append(f"branch--{mark}--001", f"{iso(0)} start repo={CAL} plan={mark} lease=x")
        got = []
        while True:
            c = run.get(BOUND)
            assert c is not None
            if c["plan"] == mark:
                run.take(1)
                return got
            got.append(c)


@pytest.fixture
def fleet(tmp_path):
    f = Fleet(tmp_path / "fleet")
    (tmp_path / "fleet" / "events.jsonl").write_text("")
    yield f
    for r in f.runs:
        r.stop()
    f.con.close()


HEAD = {"branch": ("branch--0291-x--001", f"{iso(1)} start repo={CAL} plan=0291-x lease=l"),
        "lane": ("lane--0291-x--codex", f"{iso(1)} gate-start repo={CAL} plan=0291-x runner=codex"),
        "triage": ("triage--0291-x", f"{iso(1)} gate-start repo={CAL} plan=0291-x sha=abc")}

# (log, line, [(step, state, pull_request)]): one case for each row of D2 for the three logs
LOG_ROWS = [
    ("branch", "start repo=r plan=p lease=l", [("ignition", "completed", None), ("implementation-lane", "running", None)]),
    ("branch", "routed runner=sub-sonnet x=1", [("implementation-lane", "completed", None)]),
    ("branch", "implementer-start model=m", [("implementation-session", "running", None)]),
    ("branch", "verified pr=142 detail=-", [("implementation-session", "completed", 142)]),
    ("branch", "unverified pr=- detail=whatever", [("implementation-session", "failed", None)]),
    ("branch", "ci-waiting sha=994d935f", [("ci", "running", None)]),
    ("branch", "ci-resolved sha=994d935f state=success waited=4 checks=9", [("ci", "completed", None)]),
    ("branch", "ci-resolved sha=994d935f state=failure waited=420 checks=9", [("ci", "failed", None)]),
    ("branch", "review-dispatch round=1", [("review", "running", None)]),
    ("branch", "review-approved pr=142 rounds=2 sha=454c2c20", [("review", "completed", None), ("merge-code", "waiting", None)]),
    ("branch", "review-stopped pr=142 reason=x", [("review", "failed", None)]),
    ("branch", "steward-end pr=142 state=merged released=True", [("merge-code", "completed", None)]),
    ("branch", "meeting-done pr=120", [("meeting", "completed", None)]),
    ("branch", "meeting-refused pr=120 code=1", [("meeting", "failed", None)]),
    ("lane", "gate-start repo=r plan=p sha=s", [("test-lane", "running", None)]),
    ("lane", "bundle files=3", [("test-lane", "completed", None)]),
    ("lane", "refused why=x", [("test-lane", "failed", None)]),
    ("lane", "spawn argv=codex", [("tester", "running", None)]),
    ("lane", "result files=2 gaps=12", [("tester", "completed", None)]),
    ("lane", "spawn-exit rc=1 timed_out=False", [("tester", "failed", None)]),
    ("lane", "pr number=163 branch=b", [("test-pull-request", "completed", 163)]),
    ("triage", "spawn argv=x", [("mediator", "running", None)]),
    ("triage", "verified detail=-", [("mediator", "completed", None)]),
    ("triage", "defect-issue-create attempt=1 status=201", [("follow-up", "completed", None)]),
    ("triage", "undetermined-issue-create attempt=1 status=200", [("follow-up", "completed", None)]),
]


@pytest.mark.parametrize("kind,line,want", LOG_ROWS, ids=[f"{k}-{ln.split()[0]}-{i}" for i, (k, ln, _) in enumerate(LOG_ROWS)])
def test_a_log_line_comes_out_as_its_change_within_two_seconds(fleet, kind, line, want):
    name, head = HEAD[kind]
    fleet.append(name, head)
    run = fleet.ready(fleet.start())
    t0 = time.monotonic()
    fleet.append(name, f"{iso(5)} {line}")
    got = run.take(len(want))
    assert time.monotonic() - t0 < BOUND + 0.5
    assert [(c["step"], c["state"], c["pull_request"]) for c in got] == want
    assert all(c["ts"] == iso(5) and c["plan"] == "0291-x" and c["repo"] == CAL for c in got)


def test_the_other_branch_phases_print_nothing(fleet):
    name, head = HEAD["branch"]
    fleet.append(name, head)
    run = fleet.ready(fleet.start())
    fleet.append(name, *[f"{iso(5)} {ln}" for ln in (
        "implementer-exit rc=143 timed_out=True", "lease-settled", "ci-bound sha=x",
        "ci-resolved sha=x", "steward-start", "steward-end pr=1 state=closed", "verified pr=- detail=-",
        "spawn argv=x", "result files=1", "xyz")])
    assert fleet.probe(run) == []


@pytest.mark.parametrize("kind,extra", [
    ("lane", ["spawn-exit rc=0", "spawn-exit", "pr number=x", "pr", "gate-adapter runner=x"]),
    ("triage", ["gate-findings digest=x", "defect-issue-create status=500",
                "undetermined-issue-create attempt=1", "spawn-exit rc=0"])])
def test_the_other_lane_and_triage_phases_print_nothing(fleet, kind, extra):
    name, head = HEAD[kind]
    fleet.append(name, head)
    run = fleet.ready(fleet.start())
    fleet.append(name, *[f"{iso(5)} {ln}" for ln in extra])
    assert fleet.probe(run) == []


def event(plan, ts=5, repo=CAL, typ="plan-blocked"):
    return json.dumps({"ts": iso(ts), "actor": "fleet-watch", "type": typ, "repo": repo, "pr": None,
                       "sha": None, "lease": None,
                       "detail": {"plan": plan, "reason": "overlap", "detail": "free text"}}) + "\n"


def test_a_plan_blocked_event_comes_out_as_ignition_waiting(fleet):
    run = fleet.ready(fleet.start())
    with open(fleet.root / "events.jsonl", "a") as fh:
        fh.write(event("0027-x", typ="pr-opened"))
        fh.write(event("0027-x"))
    [c] = run.take(1)
    assert c == {"ts": iso(5), "repo": CAL, "plan": "0027-x", "step": "ignition",
                 "state": "waiting", "pull_request": None}
    run.quiet()


def test_an_event_log_rotated_under_the_command_is_followed_without_loss(fleet):
    run = fleet.ready(fleet.start())
    ev = fleet.root / "events.jsonl"
    with open(ev, "a") as fh:
        fh.write(event("0001-a"))
    assert run.take(1)[0]["plan"] == "0001-a"
    with open(ev, "a") as fh:
        fh.write(event("0002-b"))
    os.rename(ev, fleet.root / "events-20261201-000000.jsonl")
    with open(ev, "w") as fh:
        fh.write(event("0003-c"))
    assert sorted(c["plan"] for c in run.take(2)) == ["0002-b", "0003-c"]
    run.quiet()


def pull(f, number, state, intakebot=1, marker=None, opened=2, closed=None, merged=None, at=None):
    f.con.execute("INSERT OR REPLACE INTO pull_request VALUES (?,?,?,?,?,?,?,?,?)", (
        CAL, number, state, iso(opened), iso(closed) if closed else None,
        iso(merged) if merged else None, marker, intakebot, iso(at if at is not None else opened)))
    f.con.commit()


def job(f, jid, pr, state, at):
    f.con.execute("INSERT OR REPLACE INTO plan_review_job VALUES (?,?,?,?,?)",
                  (jid, CAL, pr, state, 1796083200 + at))
    f.con.commit()


def shape(c):
    return (c["step"], c["state"], c["plan"], c["pull_request"], c.get("filing_pull_request"))


def test_a_filing_pull_request_opened_gives_planning_and_merge_plan(fleet):
    run = fleet.ready(fleet.start())
    t0 = time.monotonic()
    pull(fleet, 200, "open")
    got = run.take(2)
    assert time.monotonic() - t0 < BOUND + 0.5
    assert [shape(c) for c in got] == [("planning", "completed", None, 200, 200),
                                       ("merge-plan", "waiting", None, 200, 200)]
    assert all(c["ts"] == iso(2) for c in got)


def test_a_filing_pull_request_merged_and_closed(fleet):
    pull(fleet, 200, "open", marker="0300-x")
    pull(fleet, 201, "open")
    run = fleet.ready(fleet.start())
    pull(fleet, 200, "merged", marker="0300-x", merged=9, at=9)
    [c] = run.take(1)
    assert shape(c) == ("merge-plan", "completed", "0300-x", 200, None) and c["ts"] == iso(9)
    pull(fleet, 201, "closed", closed=10, at=10)
    [c] = run.take(1)
    assert shape(c) == ("merge-plan", "skipped", None, 201, 201) and c["ts"] == iso(10)
    run.quiet()


def test_a_lane_pull_request_merged_and_closed(fleet):
    for n in (300, 301, 302):
        pull(fleet, n, "open", intakebot=0)
    fleet.con.execute("INSERT INTO lane_run VALUES ('a', ?, '0291-x', 300)", (CAL,))
    fleet.con.execute("INSERT INTO lane_run VALUES ('b', ?, '0291-x', 301)", (CAL,))
    fleet.con.commit()
    run = fleet.ready(fleet.start())
    pull(fleet, 300, "merged", intakebot=0, merged=9, at=9)
    pull(fleet, 301, "closed", intakebot=0, closed=10, at=10)
    pull(fleet, 302, "merged", intakebot=0, merged=11, at=11)       # neither a filing nor a lane's
    got = run.take(2)
    assert sorted(shape(c) for c in got) == [("second-approval", "completed", "0291-x", 300, None),
                                             ("second-approval", "skipped", "0291-x", 301, None)]
    run.quiet()


@pytest.mark.parametrize("state,word", [("queued", "running"), ("claimed", "running"), ("held", "waiting"),
                                        ("done", "completed"), ("failed", "failed"), ("skipped", "skipped")])
def test_a_plan_review_job_whose_state_changes_comes_out(fleet, state, word):
    pull(fleet, 200, "open")
    job(fleet, "j1", 200, "queued", 1)
    run = fleet.ready(fleet.start())
    job(fleet, "j1", 200, "held" if state == "queued" else state, 7)
    if state == "queued":
        run.take(1)
        job(fleet, "j1", 200, "queued", 8)
    [c] = run.take(1)
    assert shape(c) == ("plan-review", word, None, 200, 200)
    job(fleet, "j1", 200, "superseded", 9)
    run.quiet()


def test_a_job_row_that_did_not_change_state_prints_nothing(fleet):
    job(fleet, "j1", 200, "done", 1)
    run = fleet.ready(fleet.start())
    job(fleet, "j1", 200, "done", 8)
    run.quiet()


def test_a_line_written_in_two_parts_prints_once_after_its_newline(fleet):
    name, head = HEAD["branch"]
    fleet.append(name, head)
    run = fleet.ready(fleet.start())
    with open(fleet.logs / f"{name}.log", "a") as fh:
        fh.write(f"{iso(5)} review-appr")
        fh.flush()
        run.quiet(1.2)
        fh.write("oved pr=1 rounds=1\n")
    assert [(c["step"], c["state"]) for c in run.take(2)] == [("review", "completed"), ("merge-code", "waiting")]
    run.quiet()


def test_a_log_created_after_the_start_is_followed_from_its_first_line(fleet):
    run = fleet.ready(fleet.start())
    name, head = HEAD["branch"]
    fleet.append(name, head, f"{iso(2)} routed runner=x")
    assert [(c["step"], c["state"]) for c in run.take(3)] == [
        ("ignition", "completed"), ("implementation-lane", "running"), ("implementation-lane", "completed")]


def test_without_since_what_is_there_prints_nothing_and_a_cut_line_is_not_read(fleet):
    name, head = HEAD["branch"]
    fleet.append(name, head, f"{iso(2)} routed runner=x")
    with open(fleet.logs / f"{name}.log", "a") as fh:
        fh.write(f"{iso(3)} implementer-st")
    pull(fleet, 200, "open")
    job(fleet, "j1", 200, "done", 3)
    (fleet.root / "events.jsonl").write_text(event("0027-x"))
    run = fleet.ready(fleet.start())
    with open(fleet.logs / f"{name}.log", "a") as fh:
        fh.write("art model=m\n")                        # completes the line cut at the start
    [c] = run.take(1)
    assert (c["step"], c["state"], c["ts"]) == ("implementation-session", "running", iso(3))
    run.quiet()
    fleet.append(name, f"{iso(6)} ci-waiting")
    assert [(c["step"], c["state"]) for c in run.take(1)] == [("ci", "running")]


def test_with_since_the_earlier_changes_come_first_oldest_first_each_once(fleet):
    fleet.append("lane--0291-x--codex", f"{iso(1000)} gate-start repo={CAL} plan=0291-x", f"{iso(1010)} bundle")
    fleet.append("branch--0291-x--001", f"{iso(1005)} start repo={CAL} plan=0291-x lease=l",
                 f"{iso(1008)} routed", f"{iso(1002)} ci-waiting")
    fleet.append("branch--old--001", f"{iso(5)} start repo={CAL} plan=old lease=l")
    pull(fleet, 200, "merged", marker="0300-x", opened=1003, merged=1004, at=1004)
    job(fleet, "j1", 200, "done", 1006)
    with open(fleet.root / "events.jsonl", "a") as fh:
        fh.write(event("0027-x", ts=1007) + event("0028-y", ts=3))
    run = fleet.start("--since", iso(1000))
    got = run.take(11)
    assert [c["ts"] for c in got] == sorted(c["ts"] for c in got)
    assert [c["ts"] for c in got][0] == iso(1000) and "old" not in {c["plan"] for c in got}
    assert len(got) == len({json.dumps(c) for c in got})
    assert ("plan-review", "completed", "0300-x", 200, None) in [shape(c) for c in got]
    run.quiet()
    fleet.append("branch--0291-x--001", f"{iso(1020)} ci-waiting")
    assert run.take(1)[0]["step"] == "ci"


def test_the_run_logs_of_case_c_give_the_fixture(fleet):
    plan = "0029-a-technical-plan-is-filed-only-after-its-author-reviewed-it"
    ids = f"repo={CAL} plan={plan}"
    fleet.append(f"branch--{plan[:20]}--001",
                 f"{iso(1800)} start {ids} lease=branch--x--001", f"{iso(1860)} routed runner=sub-sonnet",
                 f"{iso(1920)} implementer-start model=m",
                 f"{iso(1980)} implementer-exit rc=143 timed_out=True",
                 f"{iso(2040)} unverified pr=- detail=a reason", f"{iso(2100)} lease-settled")
    fleet.append(f"lane--{plan}--codex",
                 f"{iso(3600)} gate-start {ids} runner=codex", f"{iso(3660)} bundle files=1",
                 f"{iso(3720)} spawn argv=codex-exec-with-a-secret-prompt",
                 f"{iso(3780)} spawn-exit rc=0 timed_out=False", f"{iso(3840)} result files=2 gaps=0",
                 f"{iso(3900)} pr number=163 branch=lane/x")
    run = fleet.start("--since", "2026-12-01T00:00:00Z")
    got = run.take(10)
    run.quiet()
    assert got == [json.loads(ln) for ln in FIXTURE.read_text().splitlines()]


def test_no_line_holds_a_key_or_a_string_that_is_not_an_id_a_state_or_a_time(fleet):
    bait = "BAIT-argv-secret"
    fleet.append("lane--0291-x--codex", f"{iso(1)} gate-start repo={CAL} plan=0291-x",
                 f"{iso(2)} spawn argv={bait} --token={bait}", f"{iso(3)} refused why={bait}")
    fleet.append("branch--0291-x--001", f"{iso(1)} start repo={CAL} plan=0291-x lease={bait}",
                 f"{iso(2)} unverified pr=- detail={bait}")
    pull(fleet, 200, "open")
    job(fleet, "j1", 200, "failed", 5)
    (fleet.root / "events.jsonl").write_text(event("0027-x"))
    run = fleet.start("--since", iso(0))
    got = run.take(9)
    ids = {"plan", "step", "repo"}
    for c in got:
        assert set(c) <= KEYS
        assert bait not in json.dumps(c)
        assert c["state"] in ("running", "waiting", "completed", "failed", "skipped")
        assert isinstance(c["pull_request"], (int, type(None)))
        assert len(c["ts"]) == 20 and c["ts"].endswith("Z")
        assert all(isinstance(c[k], str) or (k == "plan" and c[k] is None) for k in ids)


def test_two_copies_do_not_run_together(fleet):
    first = fleet.ready(fleet.start())
    second = fleet.start()
    assert second.proc.wait(10) == 3
    assert "already running" in second.proc.stderr.read()
    assert first.proc.poll() is None


def test_a_bad_since_is_a_usage_error(tmp_path):
    env = {**os.environ, "EUNOMIA_FLEET_DIR": str(tmp_path)}
    for args in (["--since", "yesterday"], ["--since"], ["--bogus"]):
        r = subprocess.run([sys.executable, str(SCRIPT), "follow", *args], env=env,
                           capture_output=True, text=True, timeout=30)
        assert r.returncode == 2 and r.stdout == "" and "usage" in r.stderr


def digest(root):
    out = {}
    for p in sorted(root.rglob("*")):
        if p.is_file() and not p.name.startswith("fleet.db-"):
            out[str(p.relative_to(root))] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def test_sigterm_ends_with_exit_zero_and_changes_no_file(fleet):
    fleet.append(*[HEAD["branch"][0]], HEAD["branch"][1])
    fleet.con.commit()
    fleet.con.close()
    fleet.con = sqlite3.connect(fleet.db)
    before = digest(fleet.root)
    run = fleet.start()
    time.sleep(1.5)
    fleet.append("branch--0291-x--001", f"{iso(5)} routed")
    before = digest(fleet.root)
    assert run.take(1)[0]["step"] == "implementation-lane"
    assert run.stop() == 0
    assert digest(fleet.root) == before

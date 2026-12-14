"""Plan 0140 — the meeting sweep starts a job for a merged implementation's
lanes. The forge, the event file and the spawn are stubbed."""
import json
import os
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_fleet_watch import _load  # noqa: E402

REPO = "operator/eunomia"
PLAN = "0138-x"
SHA = "a" * 40
LANE_SHA = "b" * 40


def _ts(age_days=0):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - age_days * 86400))


class Forge:
    """`get_pull` distinguishes the implementation PR (923) from a lane PR:
    plan 0218 made `meeting_sweep` fetch the implementation's own head with
    `get_pull` rather than reading it off `marked_pr`'s answer, which now
    comes from the issues index and carries no `head` at all."""

    def __init__(self):
        self.lane_head = LANE_SHA
        self.impl_number = 923
        self.impl_head = SHA
        self.gone = set()

    def get_pull(self, repo, n):
        if str(n) == str(self.impl_number):
            return 200, {"head": {"sha": self.impl_head}}
        if str(n) in self.gone:
            return 404, None
        return 200, {"n": n, "head": {"sha": self.lane_head}}


@pytest.fixture
def env(tmp_path, monkeypatch):
    m = _load(tmp_path, FLEET_IMPLEMENTER_UIDS="42")
    forge = Forge()
    # No `head` — the issues index `marked_pr` reads since plan 0218 carries
    # none; `meeting_sweep` fetches it with `forge.get_pull` instead.
    impl = {"number": 923, "state": "closed", "merged": True}
    spawned, pages, current = [], [], {"v": False}
    monkeypatch.setattr(m, "repos", lambda: [REPO])
    monkeypatch.setattr(m, "marked_pr", lambda r, p, t: impl)
    monkeypatch.setattr(m, "_forge", lambda t: forge)
    monkeypatch.setattr(m, "notify", lambda *a, **k: pages.append(a))
    monkeypatch.setattr(m, "spawn_mode", lambda: "popen")
    monkeypatch.setattr(m.subprocess, "Popen",
                        lambda argv, **k: spawned.append(argv))
    not_lanes = set()                    # lane prs `lane_problem` calls not a lane
    fake = type("O", (), {
        "findings_current": staticmethod(lambda *a: current["v"]),
        "recorded_lane_prs": staticmethod(lambda plan, head: []),
        "_meet_module": staticmethod(lambda: type("M", (), {"lane_problem": staticmethod(
            lambda pull, plan, roles: "not a lane" if pull.get("n") in not_lanes else None)}))})
    monkeypatch.setattr(m.lib, "agent_roles", lambda: {})
    monkeypatch.setattr(m, "_orchestrator_module", lambda: fake)

    def events(*evs):
        with open(tmp_path / "events.jsonl", "w") as fh:
            for ev in evs:
                fh.write(json.dumps(ev) + "\n")

    def lane(age=0, pr=922, outcome="pr-opened"):
        return {"type": "lane-ended", "ts": _ts(age), "repo": REPO,
                "detail": {"plan": PLAN, "runner": "r", "pr": pr, "outcome": outcome}}

    events(lane())
    return type("E", (), dict(m=m, impl=impl, spawned=spawned, pages=pages,
                              current=current, forge=forge, events=events,
                              not_lanes=not_lanes,
                              lane=staticmethod(lane), dir=tmp_path))


def test_merged_without_findings_starts_one_job(env):
    assert env.m.meeting_sweep("t") == 1
    argv = env.spawned[0]
    assert argv[1:3] == [str(env.m.BIN / "fleet-watch"), "--meeting-job"]
    assert argv[3:7] == [REPO, PLAN, "923", SHA]


def test_current_findings_start_nothing(env):
    env.current["v"] = True
    assert env.m.meeting_sweep("t") == 0 and not env.spawned


def test_moved_lane_head_starts_a_job(env):
    env.current["v"] = False
    env.forge.lane_head = "c" * 40
    assert env.m.meeting_sweep("t") == 1


def test_open_implementation_is_the_stewards(env):
    env.impl.update(merged=False, state="open")
    assert env.m.meeting_sweep("t") == 0 and not env.spawned


def test_old_lane_event_ignored(env):
    env.events(env.lane(age=15))
    assert env.m.meeting_sweep("t") == 0 and not env.spawned


def _run_job(env, monkeypatch, meet_code):
    calls = []

    def run(argv, *a, **k):
        calls.append(Path(argv[1]).name)
        code = meet_code if argv[1].endswith("fleet-meet") else 0
        return type("R", (), dict(returncode=code, stdout="", stderr="boom"))
    monkeypatch.setattr(env.m, "_run_meeting_child", run)
    env.m.meeting_sweep("t")
    argv = env.spawned[-1]
    rc = env.m.meeting_job(*argv[3:8])
    return calls, rc


def test_exit_75_no_triage_and_waits_30_minutes(env, monkeypatch):
    calls, rc = _run_job(env, monkeypatch, 75)
    assert calls == ["fleet-meet"] and rc == 0 and not env.pages
    assert env.m.meeting_sweep("t") == 0           # inside the window
    key = env.m._meeting_key(REPO, PLAN)
    sf = env.m._meeting_dir() / f"{key}.state"
    st = json.loads(sf.read_text())
    st["ts"] -= 31 * 60
    sf.write_text(json.dumps(st))
    assert env.m.meeting_sweep("t") == 1


def test_exit_1_pages_once_and_is_not_retried(env, monkeypatch):
    calls, rc = _run_job(env, monkeypatch, 1)
    assert calls == ["fleet-meet"] and rc == 1 and len(env.pages) == 1
    assert env.m.meeting_sweep("t") == 0
    env.forge.lane_head = "c" * 40                  # a new pair of heads
    assert env.m.meeting_sweep("t") == 1


def test_success_runs_triage(env, monkeypatch):
    calls, rc = _run_job(env, monkeypatch, 0)
    assert calls == ["fleet-meet", "fleet-triage"] and rc == 0


def test_running_marker_blocks_and_stale_marker_is_replaced(env):
    assert env.m.meeting_sweep("t") == 1
    assert env.m.meeting_sweep("t") == 0           # marker held
    marker = env.m._meeting_dir() / f"{env.m._meeting_key(REPO, PLAN)}.running"
    old = time.time() - 9000
    os.utime(marker, (old, old))
    assert env.m.meeting_sweep("t") == 1


def test_launchd_spawn_accepts_the_real_meeting_key(env, monkeypatch):
    """The label check once used the lease-id regex, which a meeting key can
    never match, so every launchd spawn was refused."""
    started = []
    monkeypatch.setattr(env.m, "spawn_mode", lambda: "launchd")
    monkeypatch.setattr(env.m.fleetjob, "start",
                        lambda label, *a, **k: started.append(label))
    monkeypatch.setattr(env.m.fleetjob, "stop", lambda label: (0, ""))
    monkeypatch.setattr(env.m.fleetjob, "remove_record", lambda label: None)
    monkeypatch.setattr(env.m.fleetjob, "select_impl", lambda: "launchd")
    assert env.m.meeting_sweep("t") == 1
    assert len(started) == 1
    assert started[0].startswith(env.m.MEETING_LABEL_PREFIX)


def _job_argv(env):
    env.m.meeting_sweep("t")
    return env.spawned[-1]


def test_job_argv_carries_the_lane_numbers_sorted(env):
    env.events(env.lane(pr=930), env.lane(pr=922))
    argv = _job_argv(env)
    i = argv.index("--meeting-lanes")
    assert argv[i + 1] == "922,930"


def test_launchd_job_argv_carries_the_lane_numbers(env, monkeypatch):
    started = []
    monkeypatch.setattr(env.m, "spawn_mode", lambda: "launchd")
    monkeypatch.setattr(env.m.fleetjob, "stop", lambda *a, **k: None)
    monkeypatch.setattr(env.m.fleetjob, "remove_record", lambda *a, **k: None)
    monkeypatch.setattr(env.m.fleetjob, "select_impl", lambda: None)
    monkeypatch.setattr(env.m.fleetjob, "start",
                        lambda label, argv, e, impl=None: started.append(argv))
    env.events(env.lane(pr=930), env.lane(pr=922))
    assert env.m.meeting_sweep("t") == 1
    assert started[0][started[0].index("--meeting-lanes") + 1] == "922,930"


def _meet_argv(env, monkeypatch, lanes, code=0, stderr=""):
    seen = []

    def run(argv, *a, **k):
        seen.append(list(argv))
        return type("R", (), dict(returncode=code, stdout="", stderr=stderr))
    monkeypatch.setattr(env.m, "_run_meeting_child", run)
    env.m.meeting_job(REPO, PLAN, "923", SHA, "pair1", lanes)
    return seen[0]


def test_meeting_job_passes_one_lane_flag_per_lane(env, monkeypatch):
    argv = _meet_argv(env, monkeypatch, [922, 930])
    assert argv[argv.index("--impl"):] == ["--impl", "923", "--lane", "922",
                                           "--lane", "930"]


def test_meeting_job_without_lanes_passes_no_lane_flag(env, monkeypatch):
    assert "--lane" not in _meet_argv(env, monkeypatch, [])


def test_a_malformed_lane_list_is_usage_exit_2_and_starts_nothing(env, monkeypatch):
    ran = []
    monkeypatch.setattr(env.m, "_run_meeting_child", lambda *a, **k: ran.append(a))
    for bad in ("x", "1,,x", "0", "-3"):
        with pytest.raises(SystemExit) as e:
            env.m.main(["--meeting-job", REPO, PLAN, "923", SHA, "p",
                        "--meeting-lanes", bad])
        assert e.value.code == 2
    assert not ran


def test_a_forge_75_pages_once_per_pair(env, monkeypatch):
    err = "fleet-meet: the pull-request listing did not finish (listing ended failed (status 0))"
    _meet_argv(env, monkeypatch, [922], code=75, stderr=err)
    assert len(env.pages) == 1 and "did not answer in time" in env.pages[0][1]
    _meet_argv(env, monkeypatch, [922], code=75, stderr=err)
    assert len(env.pages) == 1                      # the retry pages nothing
    env.m.meeting_job(REPO, PLAN, "923", SHA, "pair2", [922])
    assert len(env.pages) == 2                      # a new pair is a new page


# ---------------------------------------------- plan 0278 round 5
def test_a_signal_killed_meet_is_a_failure_not_a_refusal(env, monkeypatch):
    _meet_argv(env, monkeypatch, [922], code=-9)
    assert not env.pages
    state = json.loads((env.m._meeting_dir() / f"{env.m._meeting_key(REPO, PLAN)}.state").read_text())
    assert state["code"] == 4 and state["what"] == "fleet-meet"


def test_a_stale_recorded_lane_is_not_passed_to_fleet_meet(env):
    class Orch:
        @staticmethod
        def recorded_lane_prs(plan, head):
            return [930, 940]

        @staticmethod
        def _meet_module():
            return type("M", (), {"lane_problem": staticmethod(
                lambda pull, plan, roles: None if pull["n"] == 930 else "not a lane")})

    class F:
        @staticmethod
        def get_pull(repo, n):
            return 200, {"n": n}
    env.m.lib.agent_roles = lambda: {}
    assert env.m._meeting_job_lanes(Orch, REPO, PLAN, SHA, F, [922]) == [922, 930]


# ---------------------------------------------- plan 0278 round 6
class _Orch:
    @staticmethod
    def recorded_lane_prs(plan, head):
        return [930]

    @staticmethod
    def _meet_module():
        return type("M", (), {"lane_problem": staticmethod(lambda pull, plan, roles: None)})


def test_a_recorded_lane_that_does_not_answer_defers_the_re_meeting(env):
    env.m.lib.agent_roles = lambda: {}
    for answer in ((503, None), (0, None)):
        class F:
            @staticmethod
            def get_pull(repo, n):
                return answer
        assert env.m._meeting_job_lanes(_Orch, REPO, PLAN, SHA, F, [922]) is None

    class Boom:
        @staticmethod
        def get_pull(repo, n):
            raise OSError("reset")
    assert env.m._meeting_job_lanes(_Orch, REPO, PLAN, SHA, Boom, [922]) is None

    class Gone:
        @staticmethod
        def get_pull(repo, n):
            return 404, None
    assert env.m._meeting_job_lanes(_Orch, REPO, PLAN, SHA, Gone, [922]) == [922]


def test_the_sweep_starts_no_job_while_a_recorded_lane_is_unreadable(env, monkeypatch):
    monkeypatch.setattr(env.m, "_meeting_job_lanes", lambda *a: None)
    assert env.m.meeting_sweep("t") == 0 and not env.spawned
    assert not list(env.m._meeting_dir().glob("*.running"))     # no marker left held


def test_the_meeting_failed_page_does_not_make_a_waiting_steward_live(env, tmp_path):
    logf = tmp_path / "run.log"
    logf.write_text("1 steward-start pr=7\n2 meeting-failed pr=7 head=abc\n")
    assert env.m._last_phase(logf) == "steward-start"
    logf.write_text("1 steward-start pr=7\n2 meeting-triage pr=7\n"
                    "3 meeting-failed pr=7 head=abc\n4 meeting-triaged pr=7 code=4\n")
    assert env.m._last_phase(logf) in env.m.STEWARD_WAITING_PHASES


def test_a_refusal_from_an_extra_recorded_lane_does_not_outlast_that_lane(env, monkeypatch):
    """The pair names every lane the job passes: a permanent refusal caused by an
    extra recorded lane (plan 0278 round 2) ends when that lane is gone."""
    extra = {"v": [931]}
    monkeypatch.setattr(env.m, "_meeting_job_lanes",
                        lambda orch, repo, plan, head, forge, lanes, heads_out=None:
                        sorted(set(lanes) | set(extra["v"])))
    calls, rc = _run_job(env, monkeypatch, 1)
    assert rc == 1 and len(env.pages) == 1
    assert env.m.meeting_sweep("t") == 0            # same set, still refused
    extra["v"] = []                                 # the lane was closed
    assert env.m.meeting_sweep("t") == 1


def test_a_job_releases_only_its_own_marker(env):
    key = env.m._meeting_key(REPO, PLAN)
    assert env.m._meeting_take_marker(key, "mine")
    path = env.m._meeting_dir() / f"{key}.running"
    path.write_text("someone-else")
    env.m._meeting_release_marker(path, "mine")
    assert path.exists()
    path.write_text("mine")
    env.m._meeting_release_marker(path, "mine")
    assert not path.exists()


# ---------------------------------------------- plan 0278 round 3
import subprocess as _sp
_REAL_POPEN = _sp.Popen     # the env fixture stubs Popen for the spawn tests


def test_a_timed_out_meeting_child_takes_its_whole_process_group_with_it(env, tmp_path, monkeypatch):
    """`subprocess.run` kills only the child: its lane runner would outlive it and
    the retry would run beside it. The child's group is ended."""
    import os
    import subprocess
    import sys
    import time
    monkeypatch.setattr(env.m, "_MEETING_KILL_GRACE_SECS", 1)
    monkeypatch.setattr(env.m.subprocess, "Popen", _REAL_POPEN)
    pidfile = tmp_path / "grandchild.pid"
    code = ("import subprocess,sys,time\n"
            f"p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'])\n"
            f"open({str(pidfile)!r},'w').write(str(p.pid))\n"
            "time.sleep(60)\n")
    with pytest.raises(subprocess.TimeoutExpired):
        env.m._run_meeting_child([sys.executable, "-c", code], 2)
    pid = int(pidfile.read_text())
    for _ in range(50):
        try:
            os.kill(pid, 0)
        except OSError:
            break
        time.sleep(0.1)
    else:
        os.kill(pid, 9)
        raise AssertionError("the grandchild outlived its timed-out meeting child")


def test_a_triage_timeout_is_paged_not_left_silent(env, monkeypatch):
    import subprocess

    def run(argv, *a, **k):
        if argv[1].endswith("fleet-triage"):
            raise subprocess.TimeoutExpired(argv, 1)
        return type("R", (), dict(returncode=0, stdout="", stderr=""))
    monkeypatch.setattr(env.m, "_run_meeting_child", run)
    rc = env.m.meeting_job(REPO, PLAN, "923", SHA, "pairT", [922])
    assert rc != 0 and len(env.pages) == 1 and "refused" in env.pages[0][0]


def test_a_pre_0278_exit_1_state_is_met_once_more(env, monkeypatch):
    env.events(env.lane())
    env.m.meeting_sweep("t")
    argv = env.spawned[-1]
    pair = argv[7]
    key = env.m._meeting_key(REPO, PLAN)
    (env.m._meeting_dir() / f"{key}.running").unlink()
    sf = env.m._meeting_dir() / f"{key}.state"
    sf.write_text(json.dumps({"pair": pair, "code": 1, "ts": 1.0}))
    n = len(env.spawned)
    env.m.meeting_sweep("t")
    assert len(env.spawned) == n + 1
    (env.m._meeting_dir() / f"{key}.running").unlink()
    sf.write_text(json.dumps({"pair": pair, "code": 1, "ts": 1.0, "what": "fleet-meet"}))
    env.m.meeting_sweep("t")
    assert len(env.spawned) == n + 1


def test_a_job_releases_only_the_marker_that_carries_its_token(env, monkeypatch):
    monkeypatch.setattr(env.m, "_run_meeting_child",
                        lambda argv, *a, **k: type("R", (), dict(returncode=0, stdout="", stderr="")))
    key = env.m._meeting_key(REPO, PLAN)
    marker = env.m._meeting_dir() / f"{key}.running"
    marker.write_text("someone-else")
    env.m.meeting_job(REPO, PLAN, "923", SHA, "pairK", [922], token="mine")
    assert marker.exists()
    marker.write_text("mine")
    env.m.meeting_job(REPO, PLAN, "923", SHA, "pairK", [922], token="mine")
    assert not marker.exists()


# ---------------------------------------------- plan 0278 round 5
def test_a_deleted_or_retargeted_lane_does_not_stop_the_rest(env):
    env.events(env.lane(pr=922), env.lane(pr=924), env.lane(pr=925))
    env.forge.gone.add("924")                       # deleted
    env.not_lanes.add(925)                          # retargeted since its event
    assert env.m.meeting_sweep("t") == 1
    lanes = env.spawned[0][env.spawned[0].index("--meeting-lanes") + 1]
    assert lanes == "922"


def test_an_unreadable_lane_still_defers_the_meeting(env):
    env.events(env.lane(pr=922), env.lane(pr=924))
    env.forge.get_pull_orig = env.forge.get_pull
    env.forge.get_pull = lambda repo, n: (503, None) if n == 924 else env.forge.get_pull_orig(repo, n)
    assert env.m.meeting_sweep("t") == 0 and not env.spawned


def test_two_takers_of_one_stale_marker_do_not_both_hold_it(env):
    key = env.m._meeting_key(REPO, PLAN)
    marker = env.m._meeting_dir() / f"{key}.running"
    assert env.m._meeting_take_marker(key, "first")
    old = time.time() - 9000
    os.utime(marker, (old, old))
    assert env.m._meeting_take_marker(key, "second")      # replaces the stale one
    assert not env.m._meeting_take_marker(key, "third")   # the fresh one is held
    assert marker.read_text() == "second"
    env.m._meeting_release_marker(marker, "first")        # not its holder: no-op
    assert marker.read_text() == "second"


def test_a_marker_lock_error_raises_and_is_not_contention(env, monkeypatch):
    import contextlib

    @contextlib.contextmanager
    def broken(path):
        raise PermissionError("no lock")
        yield
    monkeypatch.setattr(env.m, "_meeting_lock", broken)
    key = env.m._meeting_key(REPO, PLAN)
    with pytest.raises(OSError):
        env.m._meeting_take_marker(key, "mine")


def test_the_pair_names_a_recorded_only_lane_with_its_head():
    src = (Path(__file__).resolve().parent.parent / "bin" / "fleet-watch").read_text()
    assert 'f"x{n}:{extra_heads.get(n' in src


def test_a_started_job_does_not_replace_the_forge_credential_for_later_plans(env, monkeypatch):
    """The marker's token is not the sweep's `token`: reassigning it made every
    later plan in the loop authenticate with the marker's uuid (plan 0278 round 3)."""
    seen = []
    impl = env.impl
    monkeypatch.setattr(env.m, "marked_pr", lambda r, p, t: seen.append((p, t)) or impl)
    other = env.lane()
    other["detail"] = dict(other["detail"], plan="0002-other", pr=933)
    env.events(env.lane(), other)
    env.m.meeting_sweep("the-forge-credential")
    assert len(seen) >= 2 and {t for _, t in seen} == {"the-forge-credential"}


def test_a_marker_error_phase_does_not_make_a_waiting_steward_live(env, tmp_path):
    logf = tmp_path / "run.log"
    logf.write_text("1 steward-start pr=7\n2 meeting-marker-error pr=7 error=x\n")
    assert env.m._last_phase(logf) == "steward-start"


def test_the_marker_release_never_blocks_on_a_lock_this_process_holds(env):
    """A signal handler runs in the main thread, possibly while `take`/`release`
    holds the flock on another descriptor: a blocking flock there waits on itself."""
    import threading
    m = env.m
    path = m._meeting_dir() / "k.running"
    assert m._meeting_take_marker("k", "tok")
    done = []
    with m._meeting_lock(path):
        t = threading.Thread(target=lambda: (m._meeting_release_marker(path, "tok", wait=False),
                                             done.append(1)))
        t.start()
        t.join(5)
    assert done and path.exists()           # not released, and not deadlocked
    m._meeting_release_marker(path, "tok")
    assert not path.exists()

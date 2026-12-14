"""Tests for plan 0144 — a red main is seen, and does not spread.

No network and no model. The forge is a stub that serves main's first-parent
line with a commit-status per commit, so the cases that matter are the shapes
that fooled the fleet on 2026-10-16 and 2026-10-22: a plan-only merge on top of
a red tests commit, and a tip whose tests were still running the first time it
was read.
"""
import json
import os
import plistlib
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from test_fleet_watch import _load as _load_watch
from test_orchestrator_review import (  # noqa: F401 -- reused fixtures
    FakeForge, SHA1, SHA2, _load as _load_orch, _review, _wire_forge,
)

ROOT = Path(__file__).resolve().parent.parent
REPO = "operator/x"
TESTS = "CI / tests (push)"
LINT = "Plans / lint"


# ------------------------------------------------------------ fleet-watch side
class MainForge:
    """main as a linear first-parent line, newest first."""

    def __init__(self):
        self.line = []                       # [sha, ...] newest first
        self.statuses = {}                   # sha -> [(context, state)]
        self.status_reads = 0
        self.asked = []                      # every sha whose status was read
        self.walks = 0                       # list_commits calls
        self.n = 0

    def push(self, *statuses):
        self.n += 1
        sha = f"{self.n:040x}"
        self.line.insert(0, sha)
        self.statuses[sha] = list(statuses)
        return sha

    def get_branch(self, repo, name):
        if name.startswith("feat/") or not self.line:    # no feature branch is on origin
            return 404, None
        return 200, {"commit": {"id": self.line[0]}}

    def list_commits(self, repo, sha=None, path=None, page=1, limit=50):
        self.walks += 1
        if sha not in self.line:
            return 404, None
        rest = self.line[self.line.index(sha):][:limit]
        return 200, [{"sha": s, "parents": ([{"sha": self.line[self.line.index(s) + 1]}]
                                            if self.line.index(s) + 1 < len(self.line)
                                            else [])} for s in rest]

    def get_commit_status(self, repo, sha):
        self.status_reads += 1
        self.asked.append(sha)
        sts = self.statuses.get(sha, [])
        out = []
        for s in sts:
            if len(s) == 3:
                c, v, d = s
            else:
                c, v = s
                d = None
            entry = {"context": c, "status": v}
            if d is not None:
                entry["description"] = d
            out.append(entry)
        return 200, {"state": "", "statuses": out}


@pytest.fixture
def watch(tmp_path):
    mod = _load_watch(tmp_path / "fleet")
    forge = MainForge()
    mod._forge = lambda token: forge
    pages = []
    mod.notify = lambda title, body, label=None: (pages.append((title, body)), True)[1]
    return mod, forge, pages


def _health(mod, repo=REPO):
    return mod.main_health(repo, "tok")


def test_plan_only_commits_on_a_red_tests_commit_read_red_not_green(watch):
    mod, forge, pages = watch
    forge.push((TESTS, "success"), (LINT, "success"))
    bad = forge.push((TESTS, "failure"), (LINT, "success"))
    forge.push((LINT, "success"))
    forge.push((LINT, "success"))
    rec = _health(mod)
    assert rec["state"] == "red" and rec["sha"] == bad
    assert rec["failing"] == [TESTS]
    assert rec["red_since"] == bad
    assert len(pages) == 1 and pages[0][1].startswith(f"main is red: {REPO} {bad[:8]}")


def test_red_since_is_the_oldest_commit_of_the_current_run(watch):
    mod, forge, _ = watch
    forge.push((TESTS, "success"))
    first = forge.push((TESTS, "failure"))
    forge.push((LINT, "success"))
    forge.push((TESTS, "failure"))
    assert _health(mod)["red_since"] == first


def test_a_repository_with_no_tests_context_reads_none_pages_and_holds_nothing(watch):
    mod, forge, pages = watch
    for _ in range(60):
        forge.push((LINT, "success"))
    rec = _health(mod)
    assert rec["state"] == "none"
    assert pages == []
    assert not mod.main_hold(rec)
    assert forge.status_reads == mod.MAIN_WALK        # bounded walk


@pytest.mark.parametrize("statuses,state", [
    ([(TESTS, "success")], "green"),
    ([(LINT, "success")], "none"),
])
def test_an_unchanged_settled_tip_reads_nothing(watch, statuses, state):
    mod, forge, _ = watch
    forge.push(*statuses)
    assert _health(mod)["state"] == state
    forge.status_reads = 0
    assert _health(mod)["state"] == state
    assert forge.status_reads == 0


def test_an_unchanged_red_tip_costs_one_status_read_once_it_settles(watch):
    """A red tip is not walked again once settled, but the commit recorded
    red is read once a cycle, because a re-run changes that commit's status
    with no push. The bound is the point of the cache by tip: one read, of
    that one commit, however long the red lasts.

    Plan 0230: a plan-only merge on top makes this an inherited red (`sha`
    is not `tip`), so it is `provisional` and walked again in full each
    cycle until five minutes after the tip was first seen — only then does
    it settle into the one-status-read cache this test is named for."""
    mod, forge, pages = watch
    forge.push((TESTS, "success"))
    red = forge.push((TESTS, "failure"))
    forge.push((LINT, "success"))                         # a plan-only merge on top
    rec = _health(mod)
    assert rec["state"] == "red" and rec["provisional"] is True
    assert len(pages) == 1
    for _ in range(3):
        forge.walks = 0
        rec = _health(mod)
        assert (rec["state"], rec["sha"], rec["red_since"]) == ("red", red, red)
        assert forge.walks > 0 and rec["provisional"] is True     # still young: full walk
    rec["tip_seen_at"] -= mod.PROVISIONAL_WINDOW_SECS
    mod._write_main_health(REPO, rec)
    rec = _health(mod)
    assert rec["provisional"] is False                            # old enough now: settled
    for _ in range(3):
        forge.asked, forge.walks = [], 0
        rec = _health(mod)
        assert (rec["state"], rec["sha"], rec["red_since"]) == ("red", red, red)
        assert forge.asked == [red] and forge.walks == 0
    assert len(pages) == 1                                # still red: nothing new


@pytest.mark.parametrize("first", ["pending", "unknown"])
def test_an_unchanged_running_tip_is_read_again_and_turns_red(watch, first):
    mod, forge, pages = watch
    forge.push((TESTS, "success"))
    sha = forge.push((TESTS, "pending"))
    if first == "unknown":
        forge.get_commit_status = lambda repo, s: (500, None)
    assert _health(mod)["state"] in ("running", "unknown")
    assert pages == [] or first == "unknown"
    if first == "unknown":
        del forge.get_commit_status
    forge.statuses[sha] = [(TESTS, "failure")]            # no further push to main
    forge.status_reads = 0
    rec = _health(mod)
    assert forge.status_reads > 0
    assert rec["state"] == "red"
    assert len(pages) == 1 and "main is red" in pages[0][1]


def test_a_fix_that_lands_reads_running_then_green_once_and_releases_the_hold(watch):
    mod, forge, pages = watch
    forge.push((TESTS, "failure"))
    assert mod.main_hold(_health(mod))
    fix = forge.push((TESTS, "pending"))
    rec = _health(mod)
    assert rec["state"] == "running" and mod.main_hold(rec)       # still held
    assert len(pages) == 1
    forge.statuses[fix] = [(TESTS, "success")]                    # no further push
    rec = _health(mod)
    assert rec["state"] == "green" and not mod.main_hold(rec)
    assert len(pages) == 2 and pages[1][1].startswith(f"main is green: {REPO}")
    _health(mod)
    assert len(pages) == 2


# A commit's status changes with no push when a failed job is re-run from the
# forge's Re-run button. A red tip that was never read again kept its hold until
# some later merge moved the tip: operator/agent-guardrails was re-run green at
# 2026-11-07T04:41Z and was still held at 2026-11-15T01:34Z.
def test_a_red_tip_re_run_green_reads_green_releases_the_hold_and_pages_once(watch):
    mod, forge, pages = watch
    forge.push((TESTS, "success"))
    red = forge.push((TESTS, "failure"))
    assert REPO in mod.main_health_sweep([REPO], "tok")
    assert [title for title, _ in pages] == ["Main is red"]
    forge.statuses[red] = [(TESTS, "success")]            # re-run: same commit, no push
    assert mod.main_health_sweep([REPO], "tok") == {}     # the hold is released
    rec = json.loads(mod.main_health_path(REPO).read_text())
    assert (rec["state"], rec["completed"], rec["sha"]) == ("green", "green", red)
    assert rec["tip"] == red and rec["failing"] == [] and rec["red_since"] is None
    assert "hold_logged" not in rec and "pending_page" not in rec
    assert pages[1:] == [("Main is green", f"main is green: {REPO} {red[:8]}")]
    mod.main_health_sweep([REPO], "tok")
    assert len(pages) == 2                                # once, not once a cycle


def test_a_red_record_written_before_tips_were_re_read_clears_on_the_next_cycle(watch):
    """The record operator/agent-guardrails carried at 2026-11-15T01:34Z, written
    by a watcher that never read a red tip again, against a forge that had
    called the same commit `success` for more than a week."""
    mod, forge, pages = watch
    tip = forge.push((TESTS, "success"))
    mod._write_main_health(REPO, {
        "completed": "red", "failing": [TESTS], "hold_logged": "red",
        "red_since": tip, "repo": REPO, "sha": tip, "state": "red", "tip": tip})
    assert mod.main_health_sweep([REPO], "tok") == {}
    rec = json.loads(mod.main_health_path(REPO).read_text())
    assert rec["state"] == rec["completed"] == "green"
    assert "hold_logged" not in rec
    assert pages == [("Main is green", f"main is green: {REPO} {tip[:8]}")]


def test_a_re_run_in_progress_keeps_the_hold_and_failing_again_pages_nothing(watch):
    mod, forge, pages = watch
    red = forge.push((TESTS, "failure"))
    assert mod.main_hold(_health(mod)) and len(pages) == 1
    forge.statuses[red] = [(TESTS, "pending")]            # re-run started
    rec = _health(mod)
    assert rec["state"] == "running" and mod.main_hold(rec)      # running after red
    forge.statuses[red] = [(TESTS, "failure")]            # and failed again
    rec = _health(mod)
    assert rec["state"] == "red" and mod.main_hold(rec)
    assert len(pages) == 1                                # red, running, red
    forge.statuses[red] = [(TESTS, "pending")]
    assert mod.main_hold(_health(mod))
    forge.statuses[red] = [(TESTS, "success")]
    rec = _health(mod)
    assert rec["state"] == "green" and not mod.main_hold(rec)
    assert len(pages) == 2 and pages[1][1] == f"main is green: {REPO} {red[:8]}"


def test_one_tests_context_re_run_green_leaves_the_tip_red_on_the_other(watch):
    mod, forge, pages = watch
    mac, linux = "CI / tests (cihost)", "CI / tests (cihost-linux)"
    red = forge.push((mac, "failure"), (linux, "failure"))
    assert _health(mod)["failing"] == [mac, linux]
    forge.statuses[red] = [(mac, "success"), (linux, "failure")]
    rec = _health(mod)
    assert rec["state"] == "red" and mod.main_hold(rec)
    assert rec["failing"] == [linux]          # what a waiting review loop compares
    assert len(pages) == 1


def test_a_red_tip_whose_re_read_fails_stays_red_and_held(watch, capsys):
    """An unreadable status is no evidence that the red is over. `unknown` does
    not hold dispatch, so recording it here would open a red main to dispatch
    for as long as one status read failed."""
    mod, forge, pages = watch
    forge.push((TESTS, "failure"))
    assert REPO in mod.main_health_sweep([REPO], "tok")
    forge.get_commit_status = lambda repo, sha: (500, None)
    held = mod.main_health_sweep([REPO], "tok")
    assert REPO in held and held[REPO]["state"] == "red"
    assert "unknown_since" not in held[REPO]
    del forge.get_commit_status
    assert REPO in mod.main_health_sweep([REPO], "tok")
    assert len(pages) == 1
    assert capsys.readouterr().out.count("deferred — main red at") == 1


def test_red_pages_once_red_running_red_pages_nothing_new_green_pages_once(watch):
    mod, forge, pages = watch
    forge.push((TESTS, "success"))
    assert _health(mod)["state"] == "green" and pages == []        # first sight: quiet
    a = forge.push((TESTS, "failure"))
    _health(mod)
    _health(mod)
    assert len(pages) == 1
    b = forge.push((TESTS, "pending"))
    _health(mod)
    forge.statuses[b] = [(TESTS, "failure")]
    _health(mod)
    assert len(pages) == 1, pages                                 # red-running-red
    forge.push((TESTS, "success"))
    _health(mod)
    _health(mod)
    assert len(pages) == 2 and "green" in pages[1][1]


def test_a_page_that_did_not_deliver_is_tried_again_next_cycle(watch):
    mod, forge, pages = watch
    forge.push((TESTS, "failure"))
    mod.notify = lambda *a, **k: False
    _health(mod)
    mod.notify = lambda title, body, label=None: (pages.append(body), True)[1]
    _health(mod)
    _health(mod)
    assert len(pages) == 1


def test_unknown_for_six_hours_pages_once(watch):
    mod, forge, pages = watch
    forge.push((TESTS, "success"))
    forge.get_branch = lambda repo, name: (500, None)
    mod._write_main_health(REPO, {"repo": REPO, "tip": "t", "state": "unknown",
                                  "unknown_since": time.time() - 7 * 3600})
    assert _health(mod)["state"] == "unknown"
    assert len(pages) == 1 and "unreadable" in pages[0][0].lower()
    _health(mod)
    assert len(pages) == 1


@pytest.mark.parametrize("script,held", [
    ([(TESTS, "failure")], True),
    ([(TESTS, "failure"), (TESTS, "pending")], True),      # running after red
    ([(LINT, "success")], False),                          # none
    ([(TESTS, "success")], False),
])
def test_dispatch_is_deferred_on_red_and_running_after_red_only(watch, capsys, script,
                                                                held):
    mod, forge, _ = watch
    for st in script:
        forge.push(st)
        out = mod.main_health_sweep([REPO], "tok")
    assert (REPO in out) is held
    assert ("deferred — main red at" in capsys.readouterr().out) is held


def test_unknown_does_not_hold_dispatch(watch):
    mod, forge, _ = watch
    forge.get_branch = lambda repo, name: (500, None)
    assert mod.main_health_sweep([REPO], "tok") == {}


def test_the_deferral_is_logged_once_per_state_change(watch, capsys):
    mod, forge, _ = watch
    forge.push((TESTS, "failure"))
    for _ in range(3):
        mod.main_health_sweep([REPO], "tok")
    assert capsys.readouterr().out.count("deferred — main red at") == 1


def _cycle_forge(base, forge):
    """`base`'s plans, pull requests and protections, with main's line and its
    commit statuses served by `forge` (a MainForge)."""
    from test_fleet_watch import _ForgeDouble

    class Both(_ForgeDouble):
        def get_branch(self, repo, name):
            return forge.get_branch(repo, name)

        def get_commit_status(self, repo, sha):
            return forge.get_commit_status(repo, sha)

        def list_commits(self, repo, sha=None, path=None, page=1, limit=50):
            if path is None and sha in forge.line:
                return forge.list_commits(repo, sha=sha, limit=limit)
            return super().list_commits(repo, sha=sha, path=path, page=page,
                                        limit=limit)

    return Both(base)


def test_a_cycle_dispatches_nothing_onto_a_red_main(tmp_path, capsys):
    from test_fleet_watch import _wire, _api_factory, _stub_orchestrator
    orch, log = _stub_orchestrator(tmp_path)
    mod = _load_watch(tmp_path / "fleet", FLEET_WATCH_REPOS="operator/sniff",
                      FLEET_WATCH_CAP="1")
    forge = MainForge()
    forge.push((TESTS, "failure"))
    _wire(mod, _cycle_forge(_api_factory(), forge), orch)
    assert mod.cycle() == 0
    assert not log.exists() or log.read_text() == ""
    assert "deferred — main red at" in capsys.readouterr().out


def test_a_cycle_dispatches_again_once_the_red_tip_is_re_run_green(tmp_path):
    """The hold, end to end: the plan a red main kept back is dispatched by the
    first cycle after the red commit is re-run green, with no push to main."""
    from test_fleet_watch import (_wire, _api_factory, _stub_orchestrator,
                                  _wait_spawns)
    orch, log = _stub_orchestrator(tmp_path)
    mod = _load_watch(tmp_path / "fleet", FLEET_WATCH_REPOS="operator/sniff",
                      FLEET_WATCH_CAP="1")
    mod._quota = lambda: None          # this host's real usage meter holds nothing here
    forge = MainForge()
    red = forge.push((TESTS, "failure"))
    _wire(mod, _cycle_forge(_api_factory(), forge), orch)
    pages = []
    mod.notify = lambda title, body, label=None: (pages.append(title), True)[1]

    def skipped():
        return json.loads((tmp_path / "fleet" / "blocked.json").read_text())[
            "skipped_repos"]

    assert mod.cycle() == 0
    assert skipped() == [{"repo": "operator/sniff", "why": "main-red"}]
    forge.statuses[red] = [(TESTS, "success")]            # re-run: same commit, no push
    assert mod.cycle() == 1
    assert len(_wait_spawns(log, 1)) == 1
    assert skipped() == []
    assert [t for t in pages if t.startswith("Main is")] == ["Main is red",
                                                             "Main is green"]


def test_the_state_file_paths_agree(tmp_path):
    mod = _load_watch(tmp_path / "fleet")
    orch = _load_orch(tmp_path)
    os.environ["EUNOMIA_FLEET_DIR"] = str(tmp_path / "fleet")
    assert mod.main_health_path(REPO) == orch.main_health_path(REPO)


# --------------------------------------------------------------------- notify
def _angelia(mod, ok=True):
    sent = []

    def send(title, body):
        sent.append((title, body))
        return (ok, "sent=1" if ok else "no device registered for this app and user")
    mod._orchestrator_module = lambda: SimpleNamespace(send_angelia=send)
    return sent


def test_every_page_goes_angelia_first(tmp_path):
    mod = _load_watch(tmp_path / "fleet", FLEET_ANGELIA_URL="http://a",
                      FLEET_NTFY_URL="http://n")
    sent = _angelia(mod)
    recorded = []
    mod._record_page = lambda title, body, ok, detail, label: recorded.append(
        (ok, detail, label))
    mod.urlopen_calls = []
    assert mod.notify("t", "b") is True
    assert mod._notify_once("some-lease", "t2", "b2") is True
    assert mod.notify("t3", "b3", mod.LABEL_PIN_WATCH) is True
    assert [t for t, _ in sent] == ["t", "t2", "t3"]
    assert all(ok and "angelia" in d for ok, d, _ in recorded)


def test_a_page_falls_back_to_ntfy_when_angelia_is_not_configured(tmp_path, monkeypatch):
    mod = _load_watch(tmp_path / "fleet", FLEET_NTFY_URL="http://n/topic")
    sent = _angelia(mod)
    posted = []
    monkeypatch.setattr(mod.urllib.request, "urlopen",
                        lambda req, timeout=0: (posted.append(req.full_url),
                                                SimpleNamespace(read=lambda: b""))[1])
    mod._record_page = lambda *a: None
    assert mod.notify("t", "b") is True
    assert sent == [] and posted == ["http://n/topic"]


def test_a_page_falls_back_to_ntfy_when_angelia_delivers_nobody(tmp_path, monkeypatch):
    mod = _load_watch(tmp_path / "fleet", FLEET_ANGELIA_URL="http://a",
                      FLEET_NTFY_URL="http://n/topic")
    _angelia(mod, ok=False)
    posted = []
    monkeypatch.setattr(mod.urllib.request, "urlopen",
                        lambda req, timeout=0: (posted.append(req.full_url),
                                                SimpleNamespace(read=lambda: b""))[1])
    rows = []
    mod._record_page = lambda title, body, ok, detail, label: rows.append((ok, detail))
    assert mod.notify("t", "b") is True
    # delivered by the fallback, and the record keeps why angelia did not
    assert posted == ["http://n/topic"] and rows == [
        (True, "ntfy after angelia: no device registered for this app and user")]


def test_angelia_that_delivers_nobody_with_no_fallback_is_a_failed_page(tmp_path):
    mod = _load_watch(tmp_path / "fleet", FLEET_ANGELIA_URL="http://a")
    _angelia(mod, ok=False)
    rows = []
    mod._record_page = lambda title, body, ok, detail, label: rows.append((ok, detail))
    assert mod.notify("t", "b") is False
    assert rows[0][0] is False and "no device" in rows[0][1]


def test_the_shipped_plist_names_the_angelia_keys_and_holds_no_token():
    env = plistlib.loads(
        (ROOT / "launchd" / "org.eunomia.fleet-watch.plist").read_bytes()
    )["EnvironmentVariables"]
    for key in ("FLEET_ANGELIA_URL", "FLEET_ANGELIA_APP", "FLEET_ANGELIA_TOKEN_CMD"):
        assert key in env
    assert "FLEET_NTFY_URL" in env                     # the fallback stays
    assert "FLEET_ANGELIA_TOKEN" not in env


def test_ci_inherited_is_a_waiting_phase(tmp_path):
    mod = _load_watch(tmp_path / "fleet")
    assert "ci-inherited" in mod.STEWARD_WAITING_PHASES


# --------------------------------------------------------------- fleet-config
def test_the_two_keys_are_validated_like_the_others(tmp_path):
    mod = _load_watch(tmp_path / "fleet")
    cfg = mod.fleetconfig
    assert cfg.SETTINGS["main_tests_context_prefix"]["default"] == "CI / tests"
    assert cfg.SETTINGS["inherited_red_wait_hours"]["default"] == 12
    v = cfg.SETTINGS["inherited_red_wait_hours"]["validate"]
    assert v("1") == 1 and v(72) == 72
    for bad in ("0", "73", "x", True, ""):
        with pytest.raises(ValueError):
            v(bad)
    p = cfg.SETTINGS["main_tests_context_prefix"]["validate"]
    assert p("  CI / tests ") == "CI / tests"
    for bad in ("", "  ", "a\nb", 3):
        with pytest.raises(ValueError):
            p(bad)


# ---------------------------------------------------- plan 0227: main_tests_contexts
PFX_A, PFX_B = "ci / scenarios", "ci / firmware"
CTX_A, CTX_B = f"{PFX_A} (native) (push)", f"{PFX_B} (all envs) (push)"


def _set_contexts(mod, value, repo=REPO):
    Path(mod.fleetconfig.DB).parent.mkdir(parents=True, exist_ok=True)
    con = mod.fleetconfig.connect()
    mod.fleetconfig.set_repo_value(con, "main_tests_contexts", repo, value)
    con.close()


def test_two_prefixes_a_failure_on_either_reads_red_and_both_success_reads_green(watch):
    mod, forge, pages = watch
    _set_contexts(mod, f"{PFX_A}|{PFX_B}")
    forge.push((CTX_A, "success"), (CTX_B, "failure"), (TESTS, "failure"))
    rec = _health(mod)
    assert rec["state"] == "red" and rec["failing"] == [CTX_B]       # CI / tests not counted
    assert mod.main_hold(rec) and len(pages) == 1
    forge.push((CTX_A, "success"), (CTX_B, "success"))
    rec = _health(mod)
    assert rec["state"] == "green" and not mod.main_hold(rec)


def test_two_prefixes_partial_match_reads_running_then_turns_red(watch):
    mod, forge, pages = watch
    _set_contexts(mod, f"{PFX_A}|{PFX_B}")
    sha = forge.push((CTX_A, "success"))
    rec = _health(mod)
    assert rec["state"] == "running" and pages == []
    forge.statuses[sha] = forge.statuses[sha] + [(CTX_B, "failure")]
    forge.status_reads = 0
    rec = _health(mod)
    assert forge.status_reads > 0
    assert rec["state"] == "red" and mod.main_hold(rec)
    assert len(pages) == 1


def test_two_prefixes_partial_match_then_the_other_succeeds_reads_green(watch):
    mod, forge, pages = watch
    _set_contexts(mod, f"{PFX_A}|{PFX_B}")
    sha = forge.push((CTX_A, "success"))
    assert _health(mod)["state"] == "running"
    forge.statuses[sha] = forge.statuses[sha] + [(CTX_B, "success")]
    rec = _health(mod)
    assert rec["state"] == "green" and not mod.main_hold(rec)


def test_after_a_red_a_re_run_pending_on_one_context_keeps_the_hold(watch):
    mod, forge, pages = watch
    _set_contexts(mod, f"{PFX_A}|{PFX_B}")
    sha = forge.push((CTX_A, "success"), (CTX_B, "failure"))
    assert mod.main_hold(_health(mod))
    forge.statuses[sha] = [(CTX_A, "success"), (CTX_B, "pending")]
    rec = _health(mod)
    assert rec["state"] == "running" and mod.main_hold(rec)


def test_a_job_introduced_between_two_red_runs_still_ends_the_older_ones_walk_back(watch):
    """Plan 0227 D2, review round 2, HIGH: the every-prefix rule is for the
    deciding (newest) commit only. An older commit that predates one
    prefix's job entirely reads `running` (it cannot match that prefix), but
    every context it DOES carry succeeded, so the walk back for `red_since`
    must still stop there — exactly as it would with one prefix. Oldest
    first: C0 (A fails, B does not exist yet), C1 (A succeeds, B still does
    not exist), C2 (A fails, B succeeds) — C2 is a fresh red run, not a
    continuation of C0's."""
    mod, forge, pages = watch
    _set_contexts(mod, f"{PFX_A}|{PFX_B}")
    forge.push((CTX_A, "failure"))
    forge.push((CTX_A, "success"))
    c2 = forge.push((CTX_A, "failure"), (CTX_B, "success"))
    rec = _health(mod)
    assert rec["state"] == "red" and rec["sha"] == c2
    assert rec["red_since"] == c2


def test_settled_none_then_a_value_set_walks_once_then_settles_again(watch):
    mod, forge, pages = watch
    for _ in range(5):
        forge.push((LINT, "success"))
    assert _health(mod)["state"] == "none"
    _set_contexts(mod, PFX_A)
    forge.status_reads = 0
    rec = _health(mod)
    assert forge.status_reads > 0 and rec["state"] == "none"
    assert rec["prefixes"] == [PFX_A]
    forge.status_reads = 0
    _health(mod)
    assert forge.status_reads == 0


def test_a_record_with_no_prefixes_field_reads_nothing_and_gains_it(watch):
    mod, forge, pages = watch
    tip = forge.push((TESTS, "success"))
    mod._write_main_health(REPO, {"repo": REPO, "tip": tip, "state": "green",
                                  "sha": tip, "failing": [], "red_since": None,
                                  "completed": "green"})
    forge.status_reads = 0
    rec = _health(mod)
    assert forge.status_reads == 0
    assert rec["prefixes"] == [mod.main_tests_prefix()]


def test_a_red_record_then_a_different_value_forces_a_full_walk_not_a_red_reread(watch):
    mod, forge, pages = watch
    _set_contexts(mod, PFX_A)
    red = forge.push((CTX_A, "failure"))
    assert mod.main_hold(_health(mod))
    forge.walks = 0
    _set_contexts(mod, PFX_B)
    forge.statuses[red] = forge.statuses[red] + [(CTX_B, "success")]
    rec = _health(mod)
    assert forge.walks > 0                  # a full walk, not the red-reread shortcut
    assert rec["state"] == "green" and rec["sha"] == red


def test_prefix_change_that_reads_unknown_leaves_the_red_record_and_retries(watch):
    mod, forge, pages = watch
    _set_contexts(mod, PFX_A)
    red = forge.push((CTX_A, "failure"))
    assert mod.main_hold(_health(mod))
    _set_contexts(mod, PFX_B)
    real_get = forge.get_commit_status
    forge.get_commit_status = lambda repo, sha: (500, None)
    rec = _health(mod)
    assert rec["state"] == "red" and rec["prefixes"] == [PFX_A] and mod.main_hold(rec)
    forge.get_commit_status = real_get
    rec2 = _health(mod)
    assert rec2["prefixes"] == [PFX_B]


def test_a_failed_settings_read_falls_back_and_warns_once_per_sweep(watch, capsys):
    mod, forge, pages = watch
    _set_contexts(mod, PFX_A)
    forge.push((CTX_A, "failure"))
    assert mod.main_hold(_health(mod))
    db_path = mod.fleetconfig.DB
    os.replace(db_path, db_path + ".bak")
    os.mkdir(db_path)
    try:
        held = mod.main_health_sweep([REPO, "operator/y"], "tok")
    finally:
        os.rmdir(db_path)
        os.replace(db_path + ".bak", db_path)
    assert REPO in held and held[REPO]["state"] == "red"
    err = capsys.readouterr().err
    assert err.count("main_tests_contexts unreadable") == 1


def test_a_corrupt_settings_database_falls_back_and_keeps_the_hold(watch, capsys):
    """Plan 0227 D2/review round 2, HIGH: a `fleet.db` whose bytes are not a
    database at all raises `sqlite3.DatabaseError`, not `OperationalError` —
    the directory-as-DB case `test_a_failed_settings_read_...` above covers
    only the latter. `main_health`'s own unconditional `main_tests_prefix()`
    read must not let that escape unhandled and drop a hold the recorded
    prefixes could have kept."""
    mod, forge, pages = watch
    _set_contexts(mod, PFX_A)
    forge.push((CTX_A, "failure"))
    assert mod.main_hold(_health(mod))
    db_path = mod.fleetconfig.DB
    os.replace(db_path, db_path + ".bak")
    with open(db_path, "wb") as f:
        f.write(b"not a sqlite database, just bytes")
    try:
        held = mod.main_health_sweep([REPO, "operator/y"], "tok")
    finally:
        os.remove(db_path)
        os.replace(db_path + ".bak", db_path)
    assert REPO in held and held[REPO]["state"] == "red"
    assert held[REPO]["prefixes"] == [PFX_A]
    err = capsys.readouterr().err
    assert err.count("main_tests_contexts unreadable") == 1


def test_a_missing_settings_database_warns_nothing(watch, capsys):
    mod, forge, pages = watch
    forge.push((TESTS, "success"))
    rec = _health(mod)
    assert rec["state"] == "green"
    assert capsys.readouterr().err == ""


def test_cancelled_alone_reads_running_with_no_page_and_no_hold_on_a_green_main(watch):
    mod, forge, pages = watch
    forge.push((TESTS, "success"))
    assert _health(mod)["state"] == "green"
    forge.push((TESTS, "failure", "Has been cancelled"))
    rec = _health(mod)
    assert rec["state"] == "running" and not mod.main_hold(rec)
    assert pages == []


def test_cancelled_beside_a_real_failure_reads_red_and_failing_excludes_it(watch):
    mod, forge, pages = watch
    mac, linux = "CI / tests (cihost)", "CI / tests (cihost-linux)"
    forge.push((mac, "success"), (linux, "success"))
    forge.push((mac, "failure", "Has been cancelled"), (linux, "failure"))
    rec = _health(mod)
    assert rec["state"] == "red" and rec["failing"] == [linux]


@pytest.mark.parametrize("desc", [" has been CANCELLED ", "HAS BEEN CANCELLED"])
def test_cancelled_description_matches_case_insensitively_and_stripped(watch, desc):
    mod, forge, pages = watch
    forge.push((TESTS, "failure", desc))
    rec = _health(mod)
    assert rec["state"] == "running"


def test_a_near_miss_description_is_still_a_real_failure(watch):
    mod, forge, pages = watch
    forge.push((TESTS, "failure", "Failing after 3s (cancelled upstream)"))
    rec = _health(mod)
    assert rec["state"] == "red" and rec["failing"] == [TESTS]


def test_a_red_tip_whose_re_run_is_cancelled_stays_held(watch):
    mod, forge, pages = watch
    red = forge.push((TESTS, "failure"))
    assert mod.main_hold(_health(mod))
    forge.statuses[red] = [(TESTS, "failure", "Has been cancelled")]
    rec = _health(mod)
    assert rec["state"] == "running" and mod.main_hold(rec)


def test_a_tip_with_no_status_on_top_of_a_cancelled_commit_reads_running_then_its_own_result(
        watch):
    mod, forge, pages = watch
    forge.push((TESTS, "success"))
    red = forge.push((TESTS, "failure"))
    assert mod.main_hold(_health(mod))
    forge.statuses[red] = [(TESTS, "failure", "Has been cancelled")]
    tip = forge.push()                      # no status yet
    rec = _health(mod)
    assert rec["state"] == "running" and rec["sha"] == red
    forge.statuses[tip] = [(TESTS, "success")]
    rec = _health(mod)
    assert rec["state"] == "green" and rec["sha"] == tip


def test_running_unsettled_for_six_hours_pages_once_naming_the_missing_prefix(watch):
    mod, forge, pages = watch
    _set_contexts(mod, f"{PFX_A}|{PFX_B}")
    sha = forge.push((CTX_A, "success"))
    mod._write_main_health(REPO, {"repo": REPO, "tip": sha, "state": "running",
                                  "sha": sha, "failing": [], "red_since": None,
                                  "completed": None, "prefixes": [PFX_A, PFX_B],
                                  "own_prefixes": True,
                                  "running_since": time.time() - 7 * 3600})
    rec = _health(mod)
    assert rec["state"] == "running"
    assert len(pages) == 1 and pages[0][0] == "Main tests not finished"
    assert PFX_B in pages[0][1]
    _health(mod)
    assert len(pages) == 1


def test_a_moved_tip_restarts_the_six_hour_clock(watch):
    mod, forge, pages = watch
    sha = forge.push((TESTS, "pending"))
    mod._write_main_health(REPO, {"repo": REPO, "tip": sha, "state": "running",
                                  "sha": sha, "failing": [], "red_since": None,
                                  "completed": None, "prefixes": [mod.main_tests_prefix()],
                                  "own_prefixes": False,
                                  "running_since": time.time() - 7 * 3600})
    tip2 = forge.push((TESTS, "pending"))
    rec = _health(mod)
    assert rec["state"] == "running" and rec["tip"] == tip2
    assert pages == []


def test_none_for_six_hours_pages_once_only_for_a_repo_with_its_own_value(watch):
    mod, forge, pages = watch
    _set_contexts(mod, PFX_A)
    for _ in range(3):
        forge.push((LINT, "success"))
    tip = forge.line[0]
    mod._write_main_health(REPO, {"repo": REPO, "tip": tip, "state": "none",
                                  "sha": None, "failing": [], "red_since": None,
                                  "completed": None, "prefixes": [PFX_A],
                                  "own_prefixes": True,
                                  "none_since": time.time() - 7 * 3600})
    rec = _health(mod)
    assert rec["state"] == "none"
    assert len(pages) == 1 and pages[0][0] == "Main tests not finished"


def test_none_never_pages_for_a_repo_with_no_value_of_its_own(watch):
    mod, forge, pages = watch
    for _ in range(3):
        forge.push((LINT, "success"))
    tip = forge.line[0]
    mod._write_main_health(REPO, {"repo": REPO, "tip": tip, "state": "none",
                                  "sha": None, "failing": [], "red_since": None,
                                  "completed": None,
                                  "prefixes": [mod.main_tests_prefix()],
                                  "own_prefixes": False,
                                  "none_since": time.time() - 7 * 3600})
    rec = _health(mod)
    assert rec["state"] == "none" and pages == []


def test_an_undelivered_running_page_is_retried_next_cycle(watch):
    mod, forge, pages = watch
    sha = forge.push((TESTS, "pending"))
    mod._write_main_health(REPO, {"repo": REPO, "tip": sha, "state": "running",
                                  "sha": sha, "failing": [], "red_since": None,
                                  "completed": None, "prefixes": [mod.main_tests_prefix()],
                                  "own_prefixes": False,
                                  "running_since": time.time() - 7 * 3600})
    mod.notify = lambda *a, **k: False
    _health(mod)
    mod.notify = lambda title, body, label=None: (pages.append((title, body)), True)[1]
    _health(mod)
    _health(mod)
    assert len(pages) == 1


def test_an_devicerepo_shaped_walk_reads_green_at_the_tip_despite_an_older_cancellation(watch):
    mod, forge, pages = watch
    pfx_scenarios, pfx_firmware, pfx_ios = "ci / scenarios", "ci / firmware", "ios-ci / ios"
    ctx_scenarios = f"{pfx_scenarios} (native) (push)"
    ctx_firmware = f"{pfx_firmware} (all envs) (push)"
    ctx_ios = f"{pfx_ios} (compile, unsigned) (push)"
    _set_contexts(mod, f"{pfx_scenarios}|{pfx_firmware}|{pfx_ios}")
    forge.push((ctx_scenarios, "success"), (ctx_firmware, "failure", "Has been cancelled"))
    forge.push((ctx_scenarios, "success"), (ctx_firmware, "success"), (ctx_ios, "success"))
    rec = _health(mod)
    assert rec["state"] == "green"


# --------------------------------------------------------------- orchestrator
class CtxForge(FakeForge):
    """CI is red on SHA1 with the given contexts and green on any other sha."""

    def __init__(self, failing, **kw):
        super().__init__(**kw)
        self.failing = failing
        self.moved = False                  # a session pushed: the head is SHA2
        self.re_run_green = False           # SHA1's failed job was re-run and passed

    def get_pull(self, repo, n):
        return 200, {"head": {"sha": SHA2 if self.moved else SHA1}}

    def get_commit_status(self, repo, sha):
        if sha == SHA1 and not self.re_run_green:
            return 200, {"state": "failure", "statuses": [
                {"context": c, "status": "failure"} for c in self.failing]}
        return 200, {"state": "success", "statuses": [
            {"context": "CI / tests (push)", "status": "success"}]}


def _write_main(mod, state="red", failing=(TESTS,), red_since="a" * 40, age=0):
    path = mod.main_health_path(REPO)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "repo": REPO, "state": state, "failing": list(failing), "sha": "b" * 40,
        "red_since": red_since, "written_at": time.time() - age}))


def _orch_loop(tmp_path, *, failing=(TESTS,), reviews=None, moves=False,
               branched_after=True, sleep=None, impl=None):
    mod = _load_orch(tmp_path)
    forge = CtxForge(list(failing), heads=[SHA1],
                     reviews=reviews if reviews is not None
                     else {SHA2: [_review("APPROVED")]})
    _wire_forge(mod, forge)
    mod.review_bound = lambda repo, path=None: 3
    mod.dispatch_review = lambda *a, **k: (True, "")
    mod._branched_after = lambda wt, sha, oldest: branched_after
    mod._has_origin_main = lambda wt, sha: False          # main has a fix to merge
    pages, ran = [], []
    mod.notify = lambda title, body: (pages.append((title, body)), True)[1]
    if sleep is not None:
        mod._sleep = sleep

    def default_impl(wt, prompt, *a, **k):
        ran.append(prompt)
        forge.moved = moves
        return SimpleNamespace(timed_out=False, exit_code=0, auth_error=None,
                               backend_error=None, seconds=0)
    mod.run_implementer = impl(ran) if impl else default_impl
    mod.read_preamble = lambda path=None: "PREAMBLE"
    return mod, forge, pages, ran


def _run(mod, tmp_path):
    return mod.review_loop(REPO, "0001-a", "plans/p.md", "PLAN", 7, "br",
                           tmp_path, None, None, "lease-1")


def test_an_inherited_red_waits_then_merges_main_and_continues(tmp_path):
    mod, forge, pages, ran = _orch_loop(tmp_path, moves=True)
    _write_main(mod)
    polls = []

    def sleep(secs):
        if secs != mod.DEFAULT_STEWARD_POLL_SECS:             # await_ci's own naps
            return
        polls.append(secs)
        if len(polls) == 3:
            _write_main(mod, state="green")
    mod._sleep = sleep
    ok, why, rows = _run(mod, tmp_path)
    assert ok, why
    assert len(polls) == 3 and len(ran) == 1                  # one session only
    assert "git merge origin/main" in ran[0]
    assert "ci-inherited" in [r["verdict"] for r in rows]
    assert pages == []


def test_ci_inherited_is_written_once_and_no_fix_round_runs_while_waiting(tmp_path):
    mod, forge, pages, ran = _orch_loop(tmp_path, moves=True)
    _write_main(mod)
    notes = []
    log = SimpleNamespace(note=lambda phase, **kw: notes.append(phase))
    n = []

    def sleep(secs):
        if secs != mod.DEFAULT_STEWARD_POLL_SECS:
            return
        n.append(secs)
        assert ran == []                                     # nothing started
        if len(n) == 5:
            _write_main(mod, state="green")
    mod._sleep = sleep
    mod.review_loop(REPO, "0001-a", "plans/p.md", "PLAN", 7, "br", tmp_path,
                    None, None, "lease-1", log=log)
    assert notes.count("ci-inherited") == 1


# main can turn green with no new commit: its red commit was re-run. Until
# fleet-watch read a red tip again, `green` nearly always meant a fix had landed
# for the waiting loop to merge in.
def _re_run_green_while_waiting(mod, forge, asked, here_too=False):
    mod._has_origin_main = lambda wt, sha: (asked.append(sha), True)[1]

    def sleep(secs):
        if secs == mod.DEFAULT_STEWARD_POLL_SECS:
            _write_main(mod, state="green")
            forge.re_run_green = here_too
    mod._sleep = sleep


def test_main_green_with_nothing_to_merge_spends_no_session_on_the_merge(tmp_path):
    mod, forge, pages, ran = _orch_loop(tmp_path)
    _write_main(mod)
    asked = []
    _re_run_green_while_waiting(mod, forge, asked)
    ok, reason, rows = _run(mod, tmp_path)
    assert asked == [SHA1]
    assert "ci-inherited" in [r["verdict"] for r in rows]
    # this pull request is still red and main is green: the fix round, as today
    assert len(ran) == 1 and "git merge origin/main" not in ran[0]
    assert not ok and "merge-main" not in reason and "nothing was pushed" in reason


def test_main_and_the_pull_request_both_re_run_green_goes_on_to_review(tmp_path):
    mod, forge, pages, ran = _orch_loop(tmp_path, reviews={})
    _write_main(mod)
    _re_run_green_while_waiting(mod, forge, [], here_too=True)

    def dispatch(*a, **k):
        forge._reviews[SHA1] = [_review("APPROVED")]
        return True, ""
    mod.dispatch_review = dispatch
    ok, why, rows = _run(mod, tmp_path)
    assert ok, why
    assert ran == [] and pages == []                     # no session, no page
    assert "ci-inherited" in [r["verdict"] for r in rows]


@pytest.mark.parametrize("kw,why", [
    ({"branched_after": False}, "branched before the red run began"),
    ({"failing": (TESTS, "Other / check")}, "an extra failing context"),
])
def test_other_reds_run_the_fix_round_as_today(tmp_path, kw, why):
    mod, forge, pages, ran = _orch_loop(tmp_path, **kw)
    _write_main(mod)
    ok, reason, rows = _run(mod, tmp_path)
    assert len(ran) == 1, why
    assert "nothing was pushed" in reason


@pytest.mark.parametrize("state_kw", [
    {"age": 3600}, {"state": "unknown"}, {"state": "none"}, {"state": "running"},
    None,
])
def test_a_stale_missing_or_unsettled_state_file_fails_open(tmp_path, state_kw):
    mod, forge, pages, ran = _orch_loop(tmp_path)
    if state_kw is not None:
        _write_main(mod, **state_kw)
    ok, reason, rows = _run(mod, tmp_path)
    assert len(ran) == 1 and "nothing was pushed" in reason


def test_the_wait_passing_the_configured_hours_stops_and_pages_once(tmp_path):
    mod, forge, pages, ran = _orch_loop(tmp_path)
    _write_main(mod)
    mod.inherited_wait_hours = lambda: 1
    slept = []
    mod._sleep = lambda s: slept.append(s) if s == mod.DEFAULT_STEWARD_POLL_SECS else None
    ok, reason, rows = _run(mod, tmp_path)
    assert not ok and "inherited red outlasted the wait" in reason
    assert ran == [] and len(pages) == 1
    assert sum(slept) == 3600


def test_a_state_file_that_goes_stale_while_waiting_stops_and_pages_once(tmp_path):
    mod, forge, pages, ran = _orch_loop(tmp_path)
    _write_main(mod)

    def sleep(secs):
        if secs == mod.DEFAULT_STEWARD_POLL_SECS:
            _write_main(mod, age=3600)
    mod._sleep = sleep
    ok, reason, rows = _run(mod, tmp_path)
    assert not ok and "inherited red outlasted the wait" in reason
    assert ran == [] and len(pages) == 1


def test_an_approved_pull_request_with_an_inherited_red_is_not_pushed_to(tmp_path):
    mod, forge, pages, ran = _orch_loop(
        tmp_path, reviews={SHA1: [_review("APPROVED")]})
    _write_main(mod)
    mod._sleep = lambda s: (pytest.fail("a frozen pull request must not wait")
                            if s == mod.DEFAULT_STEWARD_POLL_SECS else None)
    ok, reason, rows = _run(mod, tmp_path)
    assert not ok
    assert "inherited red on a frozen pull request: re-run its CI" in reason
    assert ran == [] and len(pages) == 1


def test_a_merge_that_conflicts_stops_naming_the_files(tmp_path):
    git = lambda *a: subprocess.run(["git", *a], cwd=tmp_path, check=True,
                                    capture_output=True)
    git("init", "-q", "-b", "main")
    git("config", "user.email", "t@t")
    git("config", "user.name", "t")
    (tmp_path / "f.txt").write_text("1\n")
    git("add", ".")
    git("commit", "-qm", "base")
    git("checkout", "-qb", "br")
    (tmp_path / "f.txt").write_text("br\n")
    git("commit", "-qam", "br")
    git("checkout", "-q", "main")
    (tmp_path / "f.txt").write_text("main\n")
    git("commit", "-qam", "main")
    git("checkout", "-q", "br")

    def impl(ran):
        def run(wt, prompt, *a, **k):
            ran.append(prompt)
            subprocess.run(["git", "merge", "main"], cwd=wt, capture_output=True)
            return SimpleNamespace(timed_out=False, exit_code=0, auth_error=None,
                                   backend_error=None, seconds=0)
        return run
    mod, forge, pages, ran = _orch_loop(tmp_path, impl=impl)
    _write_main(mod)
    mod._sleep = lambda s: (_write_main(mod, state="green")
                            if s == mod.DEFAULT_STEWARD_POLL_SECS else None)
    ok, reason, rows = _run(mod, tmp_path)
    assert not ok and "conflicts in: f.txt" in reason


def test_branched_after_is_decided_by_the_merge_base(tmp_path):
    def git(*a, cwd):
        return subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True,
                              text=True).stdout.strip()
    origin = tmp_path / "origin"
    origin.mkdir()
    git("init", "-q", "-b", "main", cwd=origin)
    git("config", "user.email", "t@t", cwd=origin)
    git("config", "user.name", "t", cwd=origin)
    shas = []
    for i in range(3):
        (origin / "f").write_text(str(i))
        git("add", ".", cwd=origin)
        git("commit", "-qm", f"c{i}", cwd=origin)
        shas.append(git("rev-parse", "HEAD", cwd=origin))
    clone = tmp_path / "clone"
    git("clone", "-q", str(origin), str(clone), cwd=tmp_path)
    mod = _load_orch(tmp_path)
    red_since = shas[1]
    before = git("rev-parse", shas[0], cwd=clone)
    assert mod._branched_after(clone, before, red_since) is False
    assert mod._branched_after(clone, shas[1], red_since) is True
    assert mod._branched_after(clone, shas[2], red_since) is True
    assert mod._branched_after(clone, shas[2], "f" * 40) is False   # unknown: no


def test_having_origin_main_is_asked_of_main_as_it_is_now(tmp_path, monkeypatch):
    def git(*a, cwd):
        return subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True,
                              text=True).stdout.strip()

    def commit(repo, name, text):
        (repo / name).write_text(text)
        git("add", ".", cwd=repo)
        git("commit", "-qm", text, cwd=repo)
        return git("rev-parse", "HEAD", cwd=repo)

    origin = tmp_path / "origin"
    origin.mkdir()
    git("init", "-q", "-b", "main", cwd=origin)
    git("config", "user.email", "t@t", cwd=origin)
    git("config", "user.name", "t", cwd=origin)
    base = commit(origin, "f", "0")
    tip = commit(origin, "f", "1")
    clone = tmp_path / "clone"
    git("clone", "-q", str(origin), str(clone), cwd=tmp_path)
    git("config", "user.email", "t@t", cwd=clone)
    git("config", "user.name", "t", cwd=clone)
    mod = _load_orch(tmp_path)
    assert mod._has_origin_main(clone, tip) is True          # cut from main's tip
    assert mod._has_origin_main(clone, base) is False        # main has more
    git("checkout", "-qb", "br", cwd=clone)
    head = commit(clone, "g", "br")
    assert mod._has_origin_main(clone, head) is True         # its own commits on top
    assert mod._has_origin_main(clone, "f" * 40) is False    # a commit git cannot place
    # A fetch that fails answers False. This git empties FETCH_HEAD when a fetch
    # fails, so the first case leaves the last good one in place: it still says
    # yes, and only the fetch's own exit code says no.
    real_run = subprocess.run
    with monkeypatch.context() as m:
        m.setattr(mod.subprocess, "run", lambda argv, **kw: (
            SimpleNamespace(returncode=1, stdout="", stderr="")
            if argv[:2] == ["git", "fetch"] else real_run(argv, **kw)))
        assert mod._has_origin_main(clone, head) is False
    git("remote", "set-url", "origin", str(tmp_path / "gone"), cwd=clone)
    assert mod._has_origin_main(clone, head) is False
    git("remote", "set-url", "origin", str(origin), cwd=clone)
    assert mod._has_origin_main(clone, head) is True
    # main moves after the watcher's read: there is something to merge again.
    commit(origin, "f", "2")
    assert mod._has_origin_main(clone, head) is False
    git("merge", "-q", "--no-edit", "FETCH_HEAD", cwd=clone)
    assert mod._has_origin_main(clone, git("rev-parse", "HEAD", cwd=clone)) is True
    assert mod._has_origin_main(tmp_path / "absent", head) is False
    empty = tmp_path / "empty"
    empty.mkdir()
    assert mod._has_origin_main(empty, head) is False        # not a repository

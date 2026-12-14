"""Tests for `fleet-models policy preview`/`policy reseat` (plan 0247 D3/D5)
and `fleet-watch`'s policy-change comment and reseat sweeps (plan 0247 D4/D5).
"""
import importlib.machinery
import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_fleet_watch import _load as _load_watch  # noqa: E402


def _load(path, name):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def _checkout(tmp_path, policy, repos_conf="repo: operator/eunomia dispatch\n"):
    """A tmp copy of `bin/` + `config/`, with its own policy file and a
    minimal `repos.conf` — fleet-models reads both from its own checkout
    (never a second place), and a minimal repo list keeps `preview`/`reseat`
    fast and their rows free of the real fleet's noise."""
    co = tmp_path / "co"
    shutil.copytree(ROOT / "bin", co / "bin",
                    ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(ROOT / "config", co / "config")
    (co / "config" / "model-policy.json").write_text(json.dumps(policy))
    (co / "config" / "repos.conf").write_text(repos_conf)
    return co


NO_RULES = {"v": 1, "model_groups": {}, "repo_groups": {}, "deny": []}


def _deny(runner, repo, **over):
    pol = {"v": 1,
           "model_groups": {"G": {"runners": [runner]}},
           "repo_groups": {"A": {"repos": [repo]}},
           "deny": [{"models": "G", "repos": "A", "positions": ["*"],
                     "why": "test"}]}
    pol.update(over)
    return pol


@pytest.fixture
def fm_env(tmp_path, monkeypatch):
    """`make(policy, repos_conf=...)` -> (checkout, fleet-models module)
    reading an isolated `FLEET_DB` beside the checkout."""
    monkeypatch.setenv("FLEET_DB", str(tmp_path / "fleet.db"))

    def make(policy, repos_conf="repo: operator/eunomia dispatch\n"):
        co = _checkout(tmp_path, policy, repos_conf)
        return co, _load(co / "bin" / "fleet-models", "fm_preview")
    return make


# --------------------------------------------------------------------- D3 preview


def test_identical_candidate_gives_no_rows_and_exit_0(fm_env):
    co, fm = fm_env(NO_RULES)
    con = fm.connect()
    fm.set_runner(con, "operator/eunomia", "plan_reviewer", "sub-opus-5-5", actor="t")
    assert fm.preview(con, co / "config" / "model-policy.json") == {"rows": []}


def test_denying_the_stored_runner_gives_moves_with_expected_to(fm_env):
    co, fm = fm_env(NO_RULES)
    con = fm.connect()
    fm.set_runner(con, "operator/eunomia", "plan_reviewer", "sub-opus-5-5", actor="t")
    candidate = co / "cand.json"
    candidate.write_text(json.dumps(_deny("sub-opus-5-5", "operator/eunomia")))
    result = fm.preview(con, candidate)
    row = next(r for r in result["rows"] if r["position"] == "plan_reviewer")
    assert row["outcome"] == "moves"
    assert row["to"] == "sub-fable"       # first complex-tier offered runner


def test_denying_every_default_tier_member_too_gives_blocked(fm_env):
    co, fm = fm_env(NO_RULES)
    con = fm.connect()
    fm.set_runner(con, "operator/eunomia", "plan_reviewer", "sub-opus-5-5", actor="t")
    orch = fm._load_orchestrator()
    complex_runners = [m["runners"] for m in fm.tiers()["tiers"]["complex"]]
    complex_names = [n for group in complex_runners for n in group]
    policy = {"v": 1,
              "model_groups": {"G": {"runners": complex_names + ["sub-opus-5-5"]}},
              "repo_groups": {"A": {"repos": ["operator/eunomia"]}},
              "deny": [{"models": "G", "repos": "A", "positions": ["*"], "why": "t"}]}
    candidate = co / "cand.json"
    candidate.write_text(json.dumps(policy))
    result = fm.preview(con, candidate)
    row = next(r for r in result["rows"] if r["position"] == "plan_reviewer")
    assert row["outcome"] == "blocked"


def test_losing_only_other_runners_is_narrowed(fm_env):
    co, fm = fm_env(NO_RULES)
    con = fm.connect()
    fm.set_runner(con, "operator/eunomia", "plan_reviewer", "sub-fable", actor="t")
    candidate = co / "cand.json"
    candidate.write_text(json.dumps(_deny("sub-opus-5-5", "operator/eunomia")))
    result = fm.preview(con, candidate)
    row = next(r for r in result["rows"] if r["position"] == "plan_reviewer")
    assert row["outcome"] == "narrowed"
    assert "sub-opus-5-5" in row["dropped"]


def test_inherited_default_seat_reported_under_the_named_repo_only(fm_env):
    co, fm = fm_env(NO_RULES, repos_conf=(
        "repo: operator/eunomia dispatch\nrepo: operator/ares dispatch\n"))
    con = fm.connect()
    fm.set_runner(con, "default", "plan_reviewer", "sub-opus-5-5", actor="t")
    candidate = co / "cand.json"
    candidate.write_text(json.dumps(_deny("sub-opus-5-5", "operator/eunomia")))
    result = fm.preview(con, candidate)
    repos_affected = {r["repo"] for r in result["rows"] if r["position"] == "plan_reviewer"}
    assert repos_affected == {"operator/eunomia"}


def test_disabled_row_is_absent_from_preview(fm_env):
    co, fm = fm_env(NO_RULES)
    con = fm.connect()
    fm.set_runner(con, "operator/eunomia", "plan_reviewer", "sub-opus-5-5", actor="t")
    fm.disable(con, "operator/eunomia", "plan_reviewer", 1, actor="t")
    candidate = co / "cand.json"
    candidate.write_text(json.dumps(_deny("sub-opus-5-5", "operator/eunomia")))
    result = fm.preview(con, candidate)
    assert result["rows"] == []


def test_preview_cli_exit_codes(fm_env):
    co, fm = fm_env(NO_RULES)
    con = fm.connect()
    fm.set_runner(con, "operator/eunomia", "plan_reviewer", "sub-opus-5-5", actor="t")
    con.close()
    candidate = co / "cand.json"
    candidate.write_text(json.dumps(_deny("sub-opus-5-5", "operator/eunomia")))
    env = {"FLEET_DB": str(co.parent / "fleet.db")}
    import os
    full_env = dict(os.environ, **env)
    rc = subprocess.run([sys.executable, "-I", str(co / "bin" / "fleet-models"),
                         "policy", "preview", "--candidate", str(candidate)],
                        env=full_env, capture_output=True, text=True)
    assert rc.returncode == 0       # moves alone, no blocked row


# ----------------------------------------------------------------- D5 reseat (fm)


def test_reseat_moves_a_denied_seat_and_records_one_event(fm_env):
    co, fm = fm_env(NO_RULES)
    con = fm.connect()
    fm.set_runner(con, "operator/eunomia", "plan_reviewer", "sub-opus-5-5", actor="t")
    (co / "config" / "model-policy.json").write_text(
        json.dumps(_deny("sub-opus-5-5", "operator/eunomia")))
    result = fm.reseat(con, actor="fleet-watch", source="policy")
    row = next(r for r in result if r["position"] == "plan_reviewer")
    assert row == {"repo": "operator/eunomia", "position": "plan_reviewer",
                   "ordinal": 1, "outcome": "moved", "old_runner": "sub-opus-5-5",
                   "new_runner": "sub-fable"}
    assert fm.resolve(con, "operator/eunomia", "plan_reviewer", 1) == \
        ("sub-fable", "repo")
    changes = con.execute(
        "SELECT source FROM repo_model_change WHERE new_runner='sub-fable'"
    ).fetchall()
    assert changes == [("policy",)]


def test_reseat_second_run_writes_nothing(fm_env):
    co, fm = fm_env(NO_RULES)
    con = fm.connect()
    fm.set_runner(con, "operator/eunomia", "plan_reviewer", "sub-opus-5-5", actor="t")
    (co / "config" / "model-policy.json").write_text(
        json.dumps(_deny("sub-opus-5-5", "operator/eunomia")))
    fm.reseat(con, actor="fleet-watch", source="policy")
    before = con.execute("SELECT COUNT(*) FROM repo_model_change").fetchone()[0]
    again = fm.reseat(con, actor="fleet-watch", source="policy")
    after = con.execute("SELECT COUNT(*) FROM repo_model_change").fetchone()[0]
    assert again == []
    assert before == after


def test_reseat_inherited_seat_gets_its_own_row_default_unchanged(fm_env):
    co, fm = fm_env(NO_RULES, repos_conf=(
        "repo: operator/eunomia dispatch\nrepo: operator/ares dispatch\n"))
    con = fm.connect()
    fm.set_runner(con, "default", "plan_reviewer", "sub-opus-5-5", actor="t")
    (co / "config" / "model-policy.json").write_text(
        json.dumps(_deny("sub-opus-5-5", "operator/eunomia")))
    fm.reseat(con, actor="fleet-watch", source="policy")
    assert fm.resolve(con, "operator/eunomia", "plan_reviewer", 1) == \
        ("sub-fable", "repo")
    assert fm.resolve(con, "default", "plan_reviewer", 1) == \
        ("sub-opus-5-5", "repo")
    assert fm.resolve(con, "operator/ares", "plan_reviewer", 1) == \
        ("sub-opus-5-5", "default")


def test_reseat_blocked_seat_is_unchanged_and_reported_once(fm_env):
    co, fm = fm_env(NO_RULES)
    con = fm.connect()
    fm.set_runner(con, "operator/eunomia", "plan_reviewer", "sub-opus-5-5", actor="t")
    orch = fm._load_orchestrator()
    complex_names = [n for group in [m["runners"] for m in fm.tiers()["tiers"]["complex"]]
                     for n in group]
    policy = {"v": 1,
              "model_groups": {"G": {"runners": complex_names + ["sub-opus-5-5"]}},
              "repo_groups": {"A": {"repos": ["operator/eunomia"]}},
              "deny": [{"models": "G", "repos": "A", "positions": ["*"], "why": "t"}]}
    (co / "config" / "model-policy.json").write_text(json.dumps(policy))
    result = fm.reseat(con, actor="fleet-watch", source="policy")
    row = next(r for r in result if r["position"] == "plan_reviewer")
    assert row["outcome"] == "blocked"
    assert fm._raw_stored(con, "operator/eunomia", "plan_reviewer", 1) == "sub-opus-5-5"


def test_reseat_never_writes_into_a_disabled_repo_row_it_falls_back_past(fm_env):
    """A repo whose OWN row at this ordinal is disabled inherits 'default'
    exactly as `resolve` does (`_raw_stored`'s own fallback). If `reseat`
    wrote the replacement into that disabled row, `set_runner` would keep
    it disabled (plan 0048: a runner change never touches the flag) and the
    seat would go on resolving to 'default' — still denied — while `reseat`
    claimed `moved`. It must report `blocked` and write nothing there
    instead (review of eunomia#1716)."""
    co, fm = fm_env(NO_RULES)
    con = fm.connect()
    fm.set_runner(con, "operator/eunomia", "plan_reviewer", "sub-opus-5-5", actor="t")
    fm.disable(con, "operator/eunomia", "plan_reviewer", 1, actor="t")
    fm.set_runner(con, "default", "plan_reviewer", "sub-opus-5-5", actor="t")
    assert fm.resolve(con, "operator/eunomia", "plan_reviewer", 1) == \
        ("sub-opus-5-5", "default")

    (co / "config" / "model-policy.json").write_text(
        json.dumps(_deny("sub-opus-5-5", "operator/eunomia")))
    result = fm.reseat(con, actor="fleet-watch", source="policy")
    row = next(r for r in result if r["repo"] == "operator/eunomia"
              and r["position"] == "plan_reviewer")
    assert row["outcome"] == "blocked"
    row_after = con.execute(
        "SELECT runner, disabled FROM repo_model WHERE repo='operator/eunomia' "
        "AND position='plan_reviewer' AND ordinal=1").fetchone()
    assert row_after == ("sub-opus-5-5", 1), "the disabled row must be untouched"
    # The seat still resolves to the now-denied default — exactly the state
    # `reseat` could not fix — rather than a validate_runner raise masking it.
    with pytest.raises(fm.PolicyRefused):
        fm.resolve(con, "operator/eunomia", "plan_reviewer", 1)


def test_preview_reports_blocked_not_moves_for_the_same_disabled_row_case(fm_env):
    co, fm = fm_env(NO_RULES)
    con = fm.connect()
    fm.set_runner(con, "operator/eunomia", "plan_reviewer", "sub-opus-5-5", actor="t")
    fm.disable(con, "operator/eunomia", "plan_reviewer", 1, actor="t")
    fm.set_runner(con, "default", "plan_reviewer", "sub-opus-5-5", actor="t")
    candidate = co / "cand.json"
    candidate.write_text(json.dumps(_deny("sub-opus-5-5", "operator/eunomia")))
    result = fm.preview(con, candidate)
    row = next(r for r in result["rows"] if r["repo"] == "operator/eunomia"
              and r["position"] == "plan_reviewer")
    assert row["outcome"] == "blocked"


def test_load_promised_rejects_a_moves_row_missing_a_key(fm_env, tmp_path):
    co, fm = fm_env(NO_RULES)
    promised_file = tmp_path / "promised.json"
    promised_file.write_text(json.dumps({"rows": [
        {"repo": "operator/eunomia", "position": "plan_reviewer",
         "outcome": "moves", "to": "sub-fable"}]}))   # no "ordinal"
    with pytest.raises(ValueError):
        fm._load_promised(promised_file)


def test_cli_reseat_malformed_promised_file_exits_1_not_a_traceback(fm_env, tmp_path):
    co, fm = fm_env(NO_RULES)
    con = fm.connect()
    fm.set_runner(con, "operator/eunomia", "plan_reviewer", "sub-opus-5-5", actor="t")
    con.close()
    (co / "config" / "model-policy.json").write_text(
        json.dumps(_deny("sub-opus-5-5", "operator/eunomia")))
    promised_file = tmp_path / "promised.json"
    promised_file.write_text(json.dumps({"rows": [
        {"repo": "operator/eunomia", "position": "plan_reviewer",
         "outcome": "moves", "to": "sub-fable"}]}))   # no "ordinal"
    env = dict(__import__("os").environ, FLEET_DB=str(tmp_path / "fleet.db"))
    rc = subprocess.run([sys.executable, "-I", str(co / "bin" / "fleet-models"),
                         "policy", "reseat", "--promised-file", str(promised_file)],
                        env=env, capture_output=True, text=True)
    assert rc.returncode == 1, rc.stderr
    assert "Traceback" not in rc.stderr


def test_reseat_move_differing_from_promised_is_not_made_and_is_reported(fm_env):
    co, fm = fm_env(NO_RULES)
    con = fm.connect()
    fm.set_runner(con, "operator/eunomia", "plan_reviewer", "sub-opus-5-5", actor="t")
    (co / "config" / "model-policy.json").write_text(
        json.dumps(_deny("sub-opus-5-5", "operator/eunomia")))
    promised = {("operator/eunomia", "plan_reviewer", 1): "sub-codex"}  # not sub-fable
    result = fm.reseat(con, actor="fleet-watch", source="policy", promised=promised)
    row = next(r for r in result if r["position"] == "plan_reviewer")
    assert row["outcome"] == "mismatch"
    assert row["would_set"] == "sub-fable"
    assert fm._raw_stored(con, "operator/eunomia", "plan_reviewer", 1) == "sub-opus-5-5"


def test_reseat_failure_midway_leaves_other_seats_written(fm_env, monkeypatch):
    co, fm = fm_env(NO_RULES)
    con = fm.connect()
    fm.set_runner(con, "operator/eunomia", "plan_reviewer", "sub-opus-5-5", actor="t")
    fm.set_runner(con, "operator/eunomia", "code_reviewer", "sub-opus-5-5", actor="t")
    (co / "config" / "model-policy.json").write_text(
        json.dumps(_deny("sub-opus-5-5", "operator/eunomia")))

    real_set_runner = fm.set_runner
    calls = {"n": 0}

    def flaky(con, repo, position, runner, **kw):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("boom")
        return real_set_runner(con, repo, position, runner, **kw)

    monkeypatch.setattr(fm, "set_runner", flaky)
    with pytest.raises(RuntimeError):
        fm.reseat(con, actor="fleet-watch", source="policy")
    moved = con.execute(
        "SELECT position FROM repo_model WHERE runner='sub-fable'").fetchall()
    assert len(moved) == 1


# ---------------------------------------------- D4/D5: fleet-watch sweeps


class StubForge:
    def __init__(self, files_by_pr, head_by_pr, content_by_head):
        self.files_by_pr = files_by_pr
        self.head_by_pr = head_by_pr
        self.content_by_head = content_by_head
        self.list_pull_files_calls = 0

    def list_pull_files(self, repo, n, page_cap=20, limit=50):
        self.list_pull_files_calls += 1
        return 200, [{"filename": f} for f in self.files_by_pr.get(n, [])]

    def get_pull(self, repo, n):
        return 200, {"head": {"sha": self.head_by_pr[n]}}

    def get_contents(self, repo, path, ref=None):
        raw = self.content_by_head.get(ref)
        if raw is None:
            return 404, None
        import base64
        return 200, {"content": base64.b64encode(raw).decode()}


def _open_pr(n, state="open"):
    return {"number": n, "state": state}


def _recording_post_comment(posted):
    """A `post_comment` stand-in that records the call and reports success —
    the real `bin/orchestrator.post_comment` returns a bool, and the sweep
    now acts on it (review of eunomia#1716)."""
    def post(*a, **k):
        posted.append(a)
        return True
    return post


@pytest.fixture
def watch_env(tmp_path, monkeypatch):
    m = _load_watch(tmp_path)
    monkeypatch.setattr(m, "_notify_once", lambda *a, **k: None)
    monkeypatch.setattr(m, "_clear_notified", lambda *a, **k: None)
    return m, tmp_path


def _install_fm(m, monkeypatch, tmp_path, policy, repos_conf="repo: operator/eunomia dispatch\n"):
    co = _checkout(tmp_path, policy, repos_conf)
    fm = _load(co / "bin" / "fleet-models", "fm_watch")
    monkeypatch.setattr(m, "_fleet_models", lambda: fm)
    return co, fm


def test_pr_not_touching_policy_file_gets_no_comment(watch_env, monkeypatch):
    m, tmp_path = watch_env
    forge = StubForge(files_by_pr={1: ["bin/other"]}, head_by_pr={1: "a" * 40},
                      content_by_head={})
    monkeypatch.setattr(m, "_forge", lambda t: forge)
    monkeypatch.setattr(m, "_pull_items", lambda repo, token: iter([[_open_pr(1)], "end"]))
    posted = []
    m.policy_preview_sweep("tok", post_comment=_recording_post_comment(posted))
    assert posted == []


def test_comment_posted_once_per_head_then_deduped_then_again_when_content_changes(
        watch_env, monkeypatch):
    m, tmp_path = watch_env
    _install_fm(m, monkeypatch, tmp_path, NO_RULES)
    con = m._fleet_models().connect()
    m._fleet_models().set_runner(con, "operator/eunomia", "plan_reviewer",
                                 "sub-opus-5-5", actor="t")
    con.close()

    head = "a" * 40
    candidate = json.dumps(_deny("sub-opus-5-5", "operator/eunomia")).encode()
    forge = StubForge(files_by_pr={1: ["config/model-policy.json"]},
                      head_by_pr={1: head}, content_by_head={head: candidate})
    monkeypatch.setattr(m, "_forge", lambda t: forge)
    monkeypatch.setattr(m, "_pull_items", lambda repo, token: iter([[_open_pr(1)], "end"]))

    posted = []
    m.policy_preview_sweep("tok", post_comment=_recording_post_comment(posted))
    assert len(posted) == 1
    assert "moves" in posted[0][2]

    posted.clear()
    m.policy_preview_sweep("tok", post_comment=_recording_post_comment(posted))
    assert posted == [], "same head, same content: no repost"

    # The content the forge serves AT THIS HEAD is rewritten in place — not
    # how git normally behaves, but it exercises the "rendered comment's own
    # content changed, head did not" half of the dedupe key, distinct from
    # the next test's "a repo_model row changed, neither the head nor the
    # file content did" half.
    complex_names = [n for group in [g["runners"] for g in m._fleet_models(
        ).tiers()["tiers"]["complex"]] for n in group]
    blocked_policy = {"v": 1,
                      "model_groups": {"G": {"runners": complex_names + ["sub-opus-5-5"]}},
                      "repo_groups": {"A": {"repos": ["operator/eunomia"]}},
                      "deny": [{"models": "G", "repos": "A", "positions": ["*"], "why": "t"}]}
    forge.content_by_head[head] = json.dumps(blocked_policy).encode()

    posted.clear()
    m.policy_preview_sweep("tok", post_comment=_recording_post_comment(posted))
    assert len(posted) == 1
    assert posted[0][2].startswith("Do not merge")


def test_comment_reposts_after_a_blocked_seat_is_set_to_an_allowed_runner(
        watch_env, monkeypatch):
    """DoD: 'again after a blocked seat is set to an allowed runner' — the
    PR's head and the file it serves never change here; what changes is the
    `repo_model` row the comment recomputes `preview()` from on every cycle
    regardless of head, which is why `list_pull_files`'s own short-circuit
    (above `policy_preview_sweep`'s docstring) must never also short-circuit
    THIS recomputation (review of eunomia#1716)."""
    m, tmp_path = watch_env
    _install_fm(m, monkeypatch, tmp_path, NO_RULES)
    fm = m._fleet_models()
    con = fm.connect()
    fm.set_runner(con, "operator/eunomia", "plan_reviewer", "sub-opus-5-5", actor="t")
    complex_names = [n for group in [g["runners"] for g in fm.tiers()["tiers"]["complex"]]
                     for n in group]
    blocking_policy = {"v": 1,
                       "model_groups": {"G": {"runners": complex_names + ["sub-opus-5-5"]}},
                       "repo_groups": {"A": {"repos": ["operator/eunomia"]}},
                       "deny": [{"models": "G", "repos": "A", "positions": ["*"], "why": "t"}]}
    con.close()

    head = "c" * 40
    candidate = json.dumps(blocking_policy).encode()
    forge = StubForge(files_by_pr={1: ["config/model-policy.json"]},
                      head_by_pr={1: head}, content_by_head={head: candidate})
    monkeypatch.setattr(m, "_forge", lambda t: forge)
    monkeypatch.setattr(m, "_pull_items", lambda repo, token: iter([[_open_pr(1)], "end"]))

    posted = []
    m.policy_preview_sweep("tok", post_comment=_recording_post_comment(posted))
    assert len(posted) == 1
    assert posted[0][2].startswith("Do not merge")

    posted.clear()
    m.policy_preview_sweep("tok", post_comment=_recording_post_comment(posted))
    assert posted == [], "same head, same content, same DB state: no repost"

    # The owner fixes the blocked seat by hand, to a runner (a different
    # name, the same `claude-opus-5-5` model, so still general-tier) this
    # exact candidate does not deny — without touching the pull request.
    con = fm.connect()
    fm.set_runner(con, "operator/eunomia", "plan_reviewer", "sub-opus",
                  ordinal=1, actor="t")
    con.close()

    posted.clear()
    m.policy_preview_sweep("tok", post_comment=_recording_post_comment(posted))
    assert len(posted) == 1
    assert "Do not merge" not in posted[0][2]


def test_candidate_that_does_not_load_gets_a_comment_naming_the_defect(
        watch_env, monkeypatch):
    m, tmp_path = watch_env
    _install_fm(m, monkeypatch, tmp_path, NO_RULES)
    head = "b" * 40
    forge = StubForge(files_by_pr={1: ["config/model-policy.json"]},
                      head_by_pr={1: head}, content_by_head={head: b"{not json"})
    monkeypatch.setattr(m, "_forge", lambda t: forge)
    monkeypatch.setattr(m, "_pull_items", lambda repo, token: iter([[_open_pr(1)], "end"]))
    posted = []
    m.policy_preview_sweep("tok", post_comment=_recording_post_comment(posted))
    assert len(posted) == 1
    assert "does not load" in posted[0][2]


def test_failed_post_is_not_recorded_and_is_retried_next_cycle(watch_env, monkeypatch):
    """`post_comment` reports success or failure (`bin/orchestrator`'s own
    returns a bool); a sweep that writes the dedupe state regardless would
    treat a failed post as delivered and never try again (review of
    eunomia#1716)."""
    m, tmp_path = watch_env
    _install_fm(m, monkeypatch, tmp_path, NO_RULES)
    con = m._fleet_models().connect()
    m._fleet_models().set_runner(con, "operator/eunomia", "plan_reviewer",
                                 "sub-opus-5-5", actor="t")
    con.close()

    head = "d" * 40
    candidate = json.dumps(_deny("sub-opus-5-5", "operator/eunomia")).encode()
    forge = StubForge(files_by_pr={1: ["config/model-policy.json"]},
                      head_by_pr={1: head}, content_by_head={head: candidate})
    monkeypatch.setattr(m, "_forge", lambda t: forge)
    monkeypatch.setattr(m, "_pull_items", lambda repo, token: iter([[_open_pr(1)], "end"]))

    attempts = []
    m.policy_preview_sweep("tok", post_comment=lambda *a, **k: (attempts.append(a), False)[1])
    assert len(attempts) == 1
    assert m._policy_pr_state_path("operator/eunomia", 1).exists() is False

    attempts.clear()
    m.policy_preview_sweep("tok", post_comment=lambda *a, **k: (attempts.append(a), False)[1])
    assert len(attempts) == 1, "no prior state recorded: the same head is tried again"


def test_list_pull_files_is_not_called_again_once_the_head_is_known(
        watch_env, monkeypatch):
    """A fixed head's changed-file set cannot change cycle to cycle, so a
    pull request already known not to touch the policy file at this exact
    head skips `list_pull_files` on the next cycle entirely (review of
    eunomia#1716)."""
    m, tmp_path = watch_env
    _install_fm(m, monkeypatch, tmp_path, NO_RULES)
    forge = StubForge(files_by_pr={1: ["bin/other"]}, head_by_pr={1: "e" * 40},
                      content_by_head={})
    monkeypatch.setattr(m, "_forge", lambda t: forge)
    monkeypatch.setattr(m, "_pull_items", lambda repo, token: iter([[_open_pr(1)], "end"]))

    posted = []
    m.policy_preview_sweep("tok", post_comment=_recording_post_comment(posted))
    assert posted == []
    assert forge.list_pull_files_calls == 1

    m.policy_preview_sweep("tok", post_comment=_recording_post_comment(posted))
    assert posted == []
    assert forge.list_pull_files_calls == 1, "same head: list_pull_files is not repeated"


def test_list_pull_files_runs_again_once_the_head_changes(watch_env, monkeypatch):
    m, tmp_path = watch_env
    _install_fm(m, monkeypatch, tmp_path, NO_RULES)
    forge = StubForge(files_by_pr={1: ["bin/other"]}, head_by_pr={1: "e" * 40},
                      content_by_head={})
    monkeypatch.setattr(m, "_forge", lambda t: forge)
    monkeypatch.setattr(m, "_pull_items", lambda repo, token: iter([[_open_pr(1)], "end"]))

    posted = []
    m.policy_preview_sweep("tok", post_comment=_recording_post_comment(posted))
    assert forge.list_pull_files_calls == 1

    forge.head_by_pr[1] = "f" * 40
    m.policy_preview_sweep("tok", post_comment=_recording_post_comment(posted))
    assert forge.list_pull_files_calls == 2, "a new head is checked afresh"


def test_reseat_sweep_moves_only_the_promised_runner_and_records_digest(
        watch_env, monkeypatch):
    m, tmp_path = watch_env
    co, fm = _install_fm(m, monkeypatch, tmp_path, NO_RULES)
    con = fm.connect()
    fm.set_runner(con, "operator/eunomia", "plan_reviewer", "sub-opus-5-5", actor="t")
    con.close()

    new_policy = _deny("sub-opus-5-5", "operator/eunomia")
    (co / "config" / "model-policy.json").write_text(json.dumps(new_policy))
    digest = __import__("hashlib").sha256(
        (co / "config" / "model-policy.json").read_bytes()).hexdigest()
    content_dir = m._policy_state_dir() / "content"
    content_dir.mkdir(parents=True, exist_ok=True)
    (content_dir / f"{digest}.json").write_text(json.dumps({"rows": [
        {"repo": "operator/eunomia", "position": "plan_reviewer", "ordinal": 1,
         "outcome": "moves", "to": "sub-fable"}]}))

    m.policy_reseat_sweep()

    con = fm.connect()
    assert fm.resolve(con, "operator/eunomia", "plan_reviewer", 1) == \
        ("sub-fable", "repo")
    con.close()

    applied = json.loads(m._policy_applied_state_path().read_text())
    assert applied["sha256"] == digest

    # A second run with the same shipped digest is a no-op (the gate, not a
    # re-evaluation of the seats).
    con = fm.connect()
    before = con.execute("SELECT COUNT(*) FROM repo_model_change").fetchone()[0]
    con.close()
    m.policy_reseat_sweep()
    con = fm.connect()
    after = con.execute("SELECT COUNT(*) FROM repo_model_change").fetchone()[0]
    con.close()
    assert before == after

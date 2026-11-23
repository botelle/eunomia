"""Tests for bin/fleet-merge's critical-path check (plan 0201, ADR-0031 §6):
check `4b` in `decide_src`, `t3b` in `decide_tests`, and the five files
`ENFORCING` gains under ADR-0031 §7 for check 4b: the three model-policy
files, and the two readers (`fleet-models`, `fleet-style`) check 4b trusts.

Each test runs against its own tmp checkout — a copy of bin/ and config/,
with config/model-policy.json replaced by the test's own v2 policy — because
check 4b reads the policy from fleet-merge's own checkout, the same way
fleet-models does everywhere else. The fake forge stands in for
`fleetforge.Forge`, as in tests/test_fleet_merge.py (plan 0180); this file is
separate from that one because it is not that plan's lease.
"""
import base64
import importlib.machinery
import importlib.util
import json
import shutil
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
REPO = "operator/a"
PLAN = "0105-a-thing"
HEAD = "a" * 40
BASE = "b" * 40
OWN = f"plans/{PLAN}.md"
TIP = "e" * 40   # main's tip, matched by the main-health record `env` writes


def _load(name, path):
    ldr = importlib.machinery.SourceFileLoader(name, str(path))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, ldr))
    ldr.exec_module(mod)
    return mod


def _checkout(tmp_path, policy):
    co = tmp_path / "co"
    shutil.copytree(ROOT / "bin", co / "bin", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(ROOT / "config", co / "config")
    (co / "config" / "model-policy.json").write_text(json.dumps(policy))
    return co


def v2_policy(critical=None, deny=None):
    """`critical`, when given, is a (repos, paths_or_None) pair naming one
    `critical: true` repo group, `"critical-group"`; `paths=None` means a
    whole-repository group."""
    repo_groups = {}
    if critical is not None:
        repos, paths = critical
        body = {"repos": list(repos), "critical": True}
        if paths is not None:
            body["paths"] = list(paths)
        repo_groups["critical-group"] = body
    return {"v": 2, "repo_groups": repo_groups, "deny": deny or []}


def plan_text(status="ready", body="# plan\n"):
    return f"---\nid: {PLAN}\nstatus: {status}\n---\n\n{body}"


def b64(t):
    return {"content": base64.b64encode(t.encode()).decode()}


class FakeForge:
    def __init__(self):
        self.login = "mergebot"
        self.main_plans = {PLAN: plan_text("ready")}
        self.contents = {(OWN, BASE): plan_text("ready"), (OWN, HEAD): plan_text("done")}
        self.pr = {"number": 7, "body": f"Plan: {PLAN}\n", "user": {"login": "implbot"},
                   "base": {"ref": "main", "sha": BASE}, "head": {"sha": HEAD},
                   "mergeable": True}
        self.files = [{"filename": OWN}]
        self.reviews = [
            {"id": 1, "user": {"login": "revbot"}, "state": "APPROVED", "commit_id": HEAD},
            {"id": 2, "user": {"login": "rev2bot"}, "state": "APPROVED", "commit_id": HEAD}]
        self.statuses = [
            {"id": 1, "context": "eunomia/deps", "status": "success", "creator": {"login": "mergebot"}},
            {"id": 2, "context": "CI / tests", "status": "success", "creator": {"login": "ci"}}]
        self.branch = {"enable_status_check": True,
                       "status_check_contexts": ["CI / tests", "eunomia/deps"],
                       "commit": {"id": TIP}}
        self.merges = []
        self.merge_status = 200

    def get_user(self):
        return 200, {"login": self.login}

    def list_pulls(self, repo, state="all", page=1, limit=50, sort=None):
        return 200, ([{"number": self.pr["number"]}] if page == 1 else [])

    def get_pull(self, repo, n):
        return 200, dict(self.pr)

    def list_pull_files(self, repo, n, page_cap=20, limit=50):
        return 200, self.files

    def get_contents(self, repo, path, ref=None):
        if ref == "main":
            if path.startswith("plans/") and path[6:-3] in self.main_plans:
                return 200, b64(self.main_plans[path[6:-3]])
            return 404, None
        if (path, ref) in self.contents:
            return 200, b64(self.contents[(path, ref)])
        return 404, None

    def list_reviews(self, repo, n, page=1, limit=50):
        return 200, (self.reviews if page == 1 else [])

    def list_statuses(self, repo, sha, page=1, limit=50):
        return 200, (list(reversed(self.statuses)) if page == 1 else [])

    def get_branch(self, repo, name):
        return 200, self.branch

    def merge_pull(self, repo, n, head_sha):
        self.merges.append((n, head_sha))
        return self.merge_status, {}


def findings(tests=("pass",), head=HEAD, plan=PLAN, all_passed=True):
    return {
        "schema": "meeting-findings/1", "repo": REPO, "plan": plan,
        "generated_at": "2026-10-19T00:00:00Z",
        "impl": {"pr": 7, "head_sha": head},
        "lanes": [{
            "pr": 8, "head_sha": "c" * 40, "branch": "agent/tests/x/y", "runner": "r",
            "dispatch_sha": None, "prompt_sha256": None, "prompt_sha256_source": None,
            "prompt_sha256_verified": False, "prompt_sha256_reason": None,
            "prompt_sha256_lane_run": None, "review_id": None, "read_by": "h",
            "read_at": "t", "independent_reader": False, "files": [],
            "run": {"outcome": "ran", "pytest_exit": 0, "duration_s": 1.0, "reason": None},
            "counts": {"pass": 1, "fail": 0, "error": 0, "skip": 0},
            "tests": [{"id": f"t{i}", "outcome": o,
                       "pytest_outcome": {"pass": "passed", "fail": "failed",
                                          "error": "error", "skip": "skipped"}[o],
                       "reason": None, "reason_redacted": [], "source_path": "tests/lane/a.py",
                       "duration_s": 0.1} for i, o in enumerate(tests)]}],
        "not_run": [], "comparable": None, "comparability": None, "all_passed": all_passed,
        "confinement": {"profile_sha256": "d" * 64,
                        "network": {"outbound": "this-host-only", "bind": "any-local-address",
                                    "denied_ports": [8200]},
                        "env_keys": [], "timeout_seconds": 900},
    }


def put_findings(tmp_path, doc, plan=PLAN, head=HEAD):
    p = tmp_path / "work" / "meetings" / plan / head[:12] / "findings.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(doc))


def write_main_health(tmp_path, repo=REPO, tip=TIP, state="green"):
    """A fresh record for `repo` at `tip` (plan 0228 D1), as
    tests/test_fleet_merge.py's `write_main_health` writes it, so check `11
    main state` holds by default here too."""
    path = tmp_path / "main-health" / (repo.replace("/", "__") + ".json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"tip": tip, "state": state, "sha": tip,
                                "failing": [], "written_at": time.time()}))


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("EUNOMIA_FLEET_DIR", str(tmp_path))
    monkeypatch.setenv("FLEET_WORK_ROOT", str(tmp_path / "work"))
    counter = [0]

    def make(policy):
        counter[0] += 1
        co = _checkout(tmp_path / f"co{counter[0]}", policy)
        merge = _load(f"fleet_merge_crit_{counter[0]}", co / "bin" / "fleet-merge")
        fake = FakeForge()
        pages = []
        monkeypatch.setattr(merge, "_forge", lambda token: fake)
        monkeypatch.setattr(merge, "_token", lambda: ("tok", ""))
        monkeypatch.setattr(merge, "autonomy", lambda repo: "autonomous")
        monkeypatch.setattr(merge.watch, "conf_repos", lambda: ([REPO], [REPO]))
        monkeypatch.setattr(merge.watch, "notify",
                            lambda title, body, label=None: pages.append((title, body)) or True)
        fake.pages = pages
        fake.tmp = tmp_path
        put_findings(tmp_path, findings())
        write_main_health(tmp_path)
        return merge, fake
    return make


# -------------------------------------------------------- 4b: `src` PRs


def test_critical_path_hit_refuses_and_names_the_file(env, capsys):
    merge, fake = env(v2_policy(critical=([REPO], ["core/**"])))
    fake.files = [{"filename": "core/x/Y.java"}]
    assert merge.once() == 0
    out = capsys.readouterr().out
    assert fake.merges == []
    assert "4b critical paths" in out and "core/x/Y.java" in out


def test_renamed_out_of_a_critical_path_still_refuses(env, capsys):
    merge, fake = env(v2_policy(critical=([REPO], ["core/**"])))
    fake.files = [{"filename": "api/Y.java", "previous_filename": "core/x/Y.java"}]
    assert merge.once() == 0
    out = capsys.readouterr().out
    assert fake.merges == []
    assert "4b critical paths" in out


def test_a_path_outside_the_critical_group_merges(env):
    merge, fake = env(v2_policy(critical=([REPO], ["core/**"])))
    fake.files = [{"filename": "api/x.py"}]
    assert merge.once() == 0
    assert fake.merges == [(7, HEAD)]


def test_unreadable_policy_pages_and_merges_nothing(env, capsys):
    merge, fake = env(v2_policy(critical=([REPO], ["core/**"])))
    merge.models.POLICY_PATH.write_text("{not json")
    fake.files = [{"filename": "api/x.py"}]
    assert merge.once() == 0
    assert fake.merges == [] and len(fake.pages) == 1


def test_catalog_hash_mismatch_pages_and_merges_nothing(env, capsys):
    merge, fake = env(v2_policy(critical=([REPO], ["core/**"])))
    cat_path = merge.models.CATALOG_PATH
    cat = json.loads(cat_path.read_text())
    cat["models"]["bogus-model"] = {"family": "claude", "provenance": "us-hosted"}
    cat_path.write_text(json.dumps(cat))   # pin's sha256 no longer matches
    fake.files = [{"filename": "api/x.py"}]
    assert merge.once() == 0
    assert fake.merges == [] and len(fake.pages) == 1


def test_critical_repo_is_still_not_touched(env, capsys):
    merge, fake = env(v2_policy(critical=([REPO], ["core/**"])))
    merge.autonomy = lambda repo: "critical"
    fake.files = [{"filename": "core/x/Y.java"}]
    assert merge.once() == 0
    out = capsys.readouterr().out
    assert fake.merges == [] and out == "" and fake.pages == []


def test_whole_repo_critical_group_refuses_every_src_pr(env, capsys):
    merge, fake = env(v2_policy(critical=([REPO], None)))
    fake.files = [{"filename": "any/file.py"}]
    assert merge.once() == 0
    out = capsys.readouterr().out
    assert fake.merges == []
    assert "4b critical paths" in out


def test_whole_repo_critical_group_reads_autonomy_first(env, capsys):
    merge, fake = env(v2_policy(critical=([REPO], None)))
    merge.autonomy = lambda repo: "critical"
    fake.files = [{"filename": "any/file.py"}]
    assert merge.once() == 0
    out = capsys.readouterr().out
    assert fake.merges == [] and out == ""


# -------------------------------------------------------- t3b: `tests` PRs


def _as_tests_pr(fake):
    fake.pr["body"] = f"Tests-for: {PLAN}\n\nrunner: x\n"
    fake.files = [{"filename": "tests/lane/test_a.py"}]
    fake.statuses = [s for s in fake.statuses if s["context"] != "eunomia/deps"]
    fake.statuses.append({"id": 3, "context": "eunomia/meeting", "status": "success",
                          "creator": {"login": "mergebot"}, "description": "met: 1 passed"})
    fake.branch["status_check_contexts"] = ["CI / tests"]


def test_tests_pr_under_a_critical_lane_path_refuses_at_t3b(env, capsys):
    merge, fake = env(v2_policy(critical=([REPO], ["tests/lane/**"])))
    _as_tests_pr(fake)
    assert merge.once() == 0
    out = capsys.readouterr().out
    assert fake.merges == []
    assert "t3b critical paths" in out


def test_tests_pr_outside_a_critical_group_merges(env):
    merge, fake = env(v2_policy(critical=([REPO], ["core/**"])))
    _as_tests_pr(fake)
    assert merge.once() == 0
    assert fake.merges == [(7, HEAD)]


# -------------------------------------------------------- ENFORCING (D3)


def test_enforcing_gains_the_policy_files_and_readers(env):
    merge, _fake = env(v2_policy())
    for name in ("config/model-policy.json", "config/model-catalog.json",
                "config/model-catalog.pin.json", "bin/fleet-models",
                "bin/fleet-style"):
        assert name in merge.ENFORCING


@pytest.mark.parametrize("path", ["config/model-policy.json", "config/model-catalog.json",
                                  "config/model-catalog.pin.json", "bin/fleet-models",
                                  "bin/fleet-style"])
def test_a_pr_touching_a_policy_file_refuses_at_check4(env, capsys, path):
    merge, fake = env(v2_policy())
    fake.files = [{"filename": path}]
    assert merge.once() == 0
    out = capsys.readouterr().out
    assert fake.merges == []
    assert "4 protected paths" in out and path in out

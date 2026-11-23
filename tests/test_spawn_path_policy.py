"""Tests for plan 0203: `route_implementer`'s policy check judges a `change`
deny by the plan's declared `paths:`, on a `critical` repository only, and
never judges a `read` or whole-repository deny by paths at all (ADR-0031 §2
as amended, plan 0198 D5/D6).

Each test runs against a tmp checkout with its own `config/model-policy.json`
and `fleet.db`, and points `FLEET_CONFIG_BIN` at that checkout's own real
`bin/fleet-config` — not `tests/conftest.py`'s suite-wide stand-in, which
answers every `get` with `review_bar=high` regardless of the key asked for,
so `fleet-config get/set autonomy` need the real tool to mean anything here.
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


def _load(path, name):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


# A real runner from bin/orchestrator, mapped onto the vendored catalog's
# class-complex group — the same mapping test_model_policy.py pins against
# catalog drift in test_runner_model_ids_match_catalog_classes.
COMPLEX = "sub-fable"

CHANGE_REPO = "operator/change-repo"
READ_REPO = "operator/read-repo"
WHOLE_REPO = "operator/whole-repo"

# A read rule on one group, a change rule on another, and a whole-repository
# rule on a third repository (plan 0203 D2), all denying the same model.
POLICY = {
    "v": 2,
    "repo_groups": {
        "change-core": {"repos": [CHANGE_REPO], "paths": ["core/**"]},
        "read-core": {"repos": [READ_REPO], "paths": ["core/**"]},
        "whole": {"repos": [WHOLE_REPO]},
    },
    "deny": [
        {"models": "class-complex", "repos": "change-core", "positions": ["*"],
         "covers": "change", "why": "no changing core"},
        {"models": "class-complex", "repos": "read-core", "positions": ["*"],
         "covers": "read", "why": "no reading core"},
        {"models": "class-complex", "repos": "whole", "positions": ["*"],
         "covers": "change", "why": "whole repo deny"},
    ],
}


@pytest.fixture
def env(tmp_path, monkeypatch):
    """A factory `make(policy=None)` -> `(co, orch, fm)`: a tmp checkout
    carrying `policy` (`POLICY` by default) and the real vendored catalog,
    with `bin/orchestrator` and `bin/fleet-models` loaded fresh from it, and
    `FLEET_CONFIG_BIN` pointed at its own `bin/` so `fleet-config` subprocess
    calls — `repo_autonomy()`'s — run the real tool against this test's own
    `FLEET_DB`."""
    monkeypatch.setenv("FLEET_DB", str(tmp_path / "fleet.db"))
    counter = [0]

    def make(policy=None):
        counter[0] += 1
        co = tmp_path / f"co_{counter[0]}"
        shutil.copytree(ROOT / "bin", co / "bin",
                        ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(ROOT / "config", co / "config")
        (co / "config" / "model-policy.json").write_text(
            json.dumps(policy if policy is not None else POLICY))
        monkeypatch.setenv("FLEET_CONFIG_BIN", str(co / "bin"))
        # `fleet-config get autonomy` on a repo with no row answers the
        # builtin default ('critical') only once the database itself has
        # been read and found to hold nothing for it — a MISSING database
        # file is `ReadFailed`, not a builtin (resolve_repo_setting's own
        # docstring: answering builtin for a store that could not be read
        # would loosen the bar silently). A real fleet.db already exists by
        # the time anything dispatches; `list` is a side-effect-free way to
        # create the schema here too.
        r = subprocess.run([sys.executable, str(co / "bin" / "fleet-config"), "list"],
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stdout + r.stderr
        orch = _load(co / "bin" / "orchestrator", f"orch_spp_{counter[0]}")
        fm = _load(co / "bin" / "fleet-models", f"fm_spp_{counter[0]}")
        return co, orch, fm
    return make


def _set_autonomy(co, repo, value):
    r = subprocess.run([sys.executable, str(co / "bin" / "fleet-config"),
                       "set", "autonomy", value, "--repo", repo],
                      capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def _cred(orch):
    return orch.Credential("oauth_token", "x", "x", "x")


# ------------------------------------------------------- step 2: change rules


def test_change_rule_respects_declared_paths_on_critical_repo(env):
    """No `fleet-config set autonomy` call: the builtin default is
    `critical` (plan 0105), so this is the ordinary case."""
    co, orch, _fm = env()
    cred = _cred(orch)
    ov = {"EUNOMIA_IMPL_RUNNER": COMPLEX}
    allowed = orch.route_implementer({"zone": "public"}, cred, env=ov,
                                     repo=CHANGE_REPO, declared_paths=["api/**"])
    assert allowed.name == COMPLEX
    with pytest.raises(orch.Stop, match="no changing core"):
        orch.route_implementer({"zone": "public"}, cred, env=ov,
                               repo=CHANGE_REPO, declared_paths=["core/**"])


def test_no_paths_and_empty_paths_stay_strict(env):
    """An unknown lease (`None`, no `paths:` line) and an empty one
    (`paths: []`) both mean the same thing: judge every group, not just
    the ones a (non-existent) declared path happens to touch."""
    co, orch, _fm = env()
    cred = _cred(orch)
    ov = {"EUNOMIA_IMPL_RUNNER": COMPLEX}
    for declared in (None, []):
        with pytest.raises(orch.Stop, match="no changing core"):
            orch.route_implementer({"zone": "public"}, cred, env=ov,
                                   repo=CHANGE_REPO, declared_paths=declared)


def test_override_path_is_not_exempt_from_the_check(env):
    """`EUNOMIA_IMPL_RUNNER` is "subject to", never a way past, the policy
    check (route_implementer's own docstring) — shown here by the SAME
    repo and declared paths giving different answers for different
    runners, both reached through the override."""
    co, orch, _fm = env()
    cred = _cred(orch)
    # DEFAULT_RUNNER (sub-sonnet, class-focused) is not in the denied
    # group, so it is allowed even on the denied path — no override at all.
    allowed = orch.route_implementer({"zone": "public"}, cred,
                                     repo=CHANGE_REPO, declared_paths=["core/**"])
    assert allowed.name == orch.DEFAULT_RUNNER
    # EUNOMIA_IMPL_RUNNER naming the denied runner explicitly still refuses.
    with pytest.raises(orch.Stop, match="no changing core"):
        orch.route_implementer({"zone": "public"}, cred,
                               env={"EUNOMIA_IMPL_RUNNER": COMPLEX},
                               repo=CHANGE_REPO, declared_paths=["core/**"])


# --------------------------------------------- step 1: read / whole-repo


def test_read_rule_stops_whatever_paths_are_declared(env):
    co, orch, _fm = env()
    cred = _cred(orch)
    ov = {"EUNOMIA_IMPL_RUNNER": COMPLEX}
    for declared in (None, [], ["api/**"], ["core/**"]):
        with pytest.raises(orch.Stop, match="no reading core"):
            orch.route_implementer({"zone": "public"}, cred, env=ov,
                                   repo=READ_REPO, declared_paths=declared)


def test_whole_repo_rule_stops_whatever_paths_are_declared(env):
    co, orch, _fm = env()
    cred = _cred(orch)
    ov = {"EUNOMIA_IMPL_RUNNER": COMPLEX}
    for declared in (None, [], ["anything/**"]):
        with pytest.raises(orch.Stop, match="whole repo deny"):
            orch.route_implementer({"zone": "public"}, cred, env=ov,
                                   repo=WHOLE_REPO, declared_paths=declared)


def test_step1_refuses_without_relying_on_check_policy(env, monkeypatch):
    """Step 1 is judged directly off `denied_paths`, not delegated to
    `check_policy` — shown by stubbing `check_policy` to allow everything
    and confirming the read rule still refuses. (Removing step 1's own
    `raise Stop` from `route_implementer`, leaving only the later
    `check_policy` call, turns this test red — the stub would then let
    the plan through.)"""
    co, orch, _fm = env()
    real_load_sibling = orch._load_sibling

    def stubbed(name, mod_name):
        mod = real_load_sibling(name, mod_name)
        if name == "fleet-models":
            monkeypatch.setattr(mod, "check_policy", lambda *a, **k: None)
        return mod

    monkeypatch.setattr(orch, "_load_sibling", stubbed)
    cred = _cred(orch)
    ov = {"EUNOMIA_IMPL_RUNNER": COMPLEX}
    with pytest.raises(orch.Stop, match="no reading core"):
        orch.route_implementer({"zone": "public"}, cred, env=ov,
                               repo=READ_REPO, declared_paths=["api/**"])


# --------------------------------------------- the repository's class


def test_autonomous_repo_stays_strict_despite_declared_paths(env):
    co, orch, _fm = env()
    _set_autonomy(co, CHANGE_REPO, "autonomous")
    cred = _cred(orch)
    ov = {"EUNOMIA_IMPL_RUNNER": COMPLEX}
    with pytest.raises(orch.Stop, match="no changing core"):
        orch.route_implementer({"zone": "public"}, cred, env=ov,
                               repo=CHANGE_REPO, declared_paths=["api/**"])


def test_unreadable_autonomy_class_stays_strict(env):
    co, orch, _fm = env()
    bad = co / "bin" / "fleet-config"
    bad.write_text("#!/bin/sh\nexit 7\n")
    bad.chmod(0o755)
    cred = _cred(orch)
    ov = {"EUNOMIA_IMPL_RUNNER": COMPLEX}
    with pytest.raises(orch.Stop, match="no changing core"):
        orch.route_implementer({"zone": "public"}, cred, env=ov,
                               repo=CHANGE_REPO, declared_paths=["api/**"])


# ----------------------------------------- D1 step 3: what gets said


def test_change_hold_note_and_comment_carry_the_globs(env):
    co, orch, _fm = env()
    cred = _cred(orch)
    ov = {"EUNOMIA_IMPL_RUNNER": COMPLEX}
    runner = orch.route_implementer({"zone": "public"}, cred, env=ov,
                                    repo=CHANGE_REPO, declared_paths=["api/**"])
    rules, globs = orch.implementer_change_hold(runner.name, CHANGE_REPO, runner)
    assert globs == ("core/**",)
    assert len(rules) == 1 and rules[0]["why"] == "no changing core"
    note = orch.change_hold_note(rules, globs)
    assert "core/**" in note and "may not touch" in note
    comment = orch.change_hold_comment(runner.name, rules, globs)
    assert "core/**" in comment and "no changing core" in comment


def test_change_hold_is_empty_without_a_matching_rule(env):
    co, orch, _fm = env()
    cred = _cred(orch)
    runner = orch.route_implementer({"zone": "public"}, cred, repo="operator/clean")
    held = orch.implementer_change_hold(runner.name, "operator/clean", runner)
    assert held == ((), ())
    rules, globs = held
    assert orch.change_hold_note(rules, globs) == ""


# --------------------------------------------- declared_plan_paths readers


PLAN_BLOCK = """\
---
id: 0001-x
status: ready
repo: operator/x
zone: public
tier: 1
paths:
  - "bin/thing"
  - "tests/test_thing.py"
---

# A title

## 3. Boundaries
- nothing
"""

PLAN_INLINE = """\
---
id: 0001-x
status: ready
repo: operator/x
zone: public
tier: 1
paths: ["bin/thing", "tests/test_thing.py"]
---

# A title

## 3. Boundaries
- nothing
"""


def test_block_and_inline_paths_read_plan_the_real_spawn_path_agree(env, tmp_path):
    co, orch, _fm = env()
    for i, text in enumerate((PLAN_BLOCK, PLAN_INLINE)):
        wt = tmp_path / f"wt_{i}"
        (wt / "plans").mkdir(parents=True)
        (wt / "plans" / "0001-x.md").write_text(text)
        _fm_dict, plan_text = orch.read_plan(wt, "plans/0001-x.md")
        assert orch.declared_plan_paths(plan_text) == [
            "bin/thing", "tests/test_thing.py"]


def test_no_paths_line_and_no_front_matter_are_both_none(env):
    co, orch, _fm = env()
    assert orch.declared_plan_paths("# no front matter at all") is None
    no_paths = "---\nid: x\nstatus: ready\n---\n\n# title\n"
    assert orch.declared_plan_paths(no_paths) is None


def test_parse_list_field_matches_fleet_watch_reader(env):
    """`bin/fleet-plan`'s `parse_list_field` and `bin/fleet-watch`'s
    `_parse_list_field` are deliberately kept as two copies of the same
    reader (standalone-scripts convention); this is what proves they
    still agree."""
    co, orch, _fm = env()
    fp = _load(co / "bin" / "fleet-plan", "fp_spp")
    fw = _load(co / "bin" / "fleet-watch", "fw_spp")
    for text in (PLAN_BLOCK, PLAN_INLINE):
        m = orch._FM.match(text)
        assert fp.parse_list_field(m.group(1), "paths") == \
            fw._parse_list_field(m.group(1), "paths")

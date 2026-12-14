"""Tests for config/model-policy.json and its three enforcement points (plan
0155), and for the v2 path-scoped schema, the vendored catalog, and the D6/D7
surfaces plan 0198 adds on top (ADR-0031).

Each test runs against a copy of bin/ with its own config/ beside it, because
fleet-models reads the policy from its own checkout and from nowhere else.
"""
import hashlib
import importlib.machinery
import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

NO_RULES = {"v": 1, "model_groups": {}, "repo_groups": {}, "deny": []}


def _load(path, name):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def _checkout(tmp_path, policy):
    """A tmp checkout: a copy of bin/ and a config/ holding `policy` (a dict, a
    raw string, or None for no file)."""
    shutil.copytree(ROOT / "bin", tmp_path / "bin",
                    ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(ROOT / "config", tmp_path / "config")
    (tmp_path / "config" / "model-policy.json").unlink()
    if policy is not None:
        text = policy if isinstance(policy, str) else json.dumps(policy)
        (tmp_path / "config" / "model-policy.json").write_text(text)
    return tmp_path


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("FLEET_DB", str(tmp_path / "fleet.db"))

    def make(policy):
        co = _checkout(tmp_path / "co", policy)
        return co, _load(co / "bin" / "fleet-models", "fm_co")
    return make


def deny_a(**over):
    pol = {"v": 1,
           "model_groups": {"G": {"runners": ["sub-opus"]}},
           "repo_groups": {"A": {"repos": ["operator/a"]}},
           "deny": [{"models": "G", "repos": "A", "positions": ["*"], "why": "because"}]}
    pol.update(over)
    return pol


def test_shipped_policy_parses_and_has_no_deny_rules():
    pol = json.loads((ROOT / "config" / "model-policy.json").read_text())
    assert pol["deny"] == []
    fm = _load(ROOT / "bin" / "fleet-models", "fm_shipped")
    assert fm.load_policy()["deny"] == []


DEFECTS = {
    "missing file": (None, "cannot be read"),
    "bad json": ("{nope", "not valid JSON"),
    "unknown key": (dict(NO_RULES, extra=1), "unknown key 'extra'"),
    "unknown v": (dict(NO_RULES, v=3), "unknown v"),
    "undefined model group": (deny_a(model_groups={}), "model group 'G'"),
    "undefined repo group": (deny_a(repo_groups={}), "repo group 'A'"),
    "unknown runner": (deny_a(model_groups={"G": {"runners": ["nope"]}}),
                       "runner 'nope'"),
    "unknown family": (deny_a(model_groups={"G": {"families": ["nope"]}}),
                       "family 'nope'"),
    "unknown class": (deny_a(model_groups={"G": {"provenance": ["nope"]}}),
                      "provenance class 'nope'"),
    "unknown position": (deny_a(deny=[{"models": "G", "repos": "A",
                                       "positions": ["nope"], "why": "x"}]),
                         "position 'nope'"),
    "missing why": (deny_a(deny=[{"models": "G", "repos": "A", "positions": ["*"]}]),
                    "lacks 'why'"),
    "all_except cycle": (deny_a(repo_groups={"A": {"all_except": ["B"]},
                                             "B": {"all_except": ["A"]}}),
                         "cycle"),
}


@pytest.mark.parametrize("name", sorted(DEFECTS))
def test_defective_policy_refuses_every_set_and_resolve(env, name):
    policy, needle = DEFECTS[name]
    _co, fm = env(policy)
    con = fm.connect()
    with pytest.raises(fm.PolicyRefused, match=needle):
        fm.set_runner(con, "operator/b", "implementer", "sub-opus")
    # a row that got into the table anyway still refuses to resolve
    con.execute("INSERT INTO repo_model (repo, position, ordinal, runner, disabled) "
                "VALUES ('operator/b','implementer',1,'sub-opus',0)")
    with pytest.raises(fm.PolicyRefused, match=needle):
        fm.resolve(con, "operator/b", "implementer")


def test_deny_for_listed_repo_at_every_position(env):
    _co, fm = env(deny_a())
    con = fm.connect()
    for pos in ("implementer", "tester", "code_reviewer"):
        with pytest.raises(fm.PolicyRefused, match="because"):
            fm.set_runner(con, "operator/a", pos, "sub-opus")
    fm.set_runner(con, "operator/b", "implementer", "sub-opus")
    assert fm.resolve(con, "operator/b", "implementer") == ("sub-opus", "repo")
    con.execute("INSERT INTO repo_model (repo, position, ordinal, runner, disabled) "
                "VALUES ('operator/a','implementer',1,'sub-opus',0)")
    with pytest.raises(fm.PolicyRefused):
        fm.resolve(con, "operator/a", "implementer")


def test_position_list_limits_the_rule(env):
    pol = deny_a()
    pol["deny"][0]["positions"] = ["tester"]
    _co, fm = env(pol)
    con = fm.connect()
    fm.set_runner(con, "operator/a", "implementer", "sub-opus")
    with pytest.raises(fm.PolicyRefused):
        fm.set_runner(con, "operator/a", "tester", "sub-opus")


ALL_EXCEPT = {"v": 1,
              "model_groups": {"G": {"runners": ["sub-opus"]}},
              "repo_groups": {"bake": {"repos": ["operator/bake"]},
                              "rest": {"all_except": ["bake"]}},
              "deny": [{"models": "G", "repos": "rest", "positions": ["*"],
                        "why": "bakeoff only"}]}


def test_all_except_denies_a_repo_named_nowhere(env):
    _co, fm = env(ALL_EXCEPT)
    con = fm.connect()
    fm.set_runner(con, "operator/bake", "implementer", "sub-opus")
    with pytest.raises(fm.PolicyRefused, match="bakeoff only"):
        fm.set_runner(con, "operator/created-tomorrow", "implementer", "sub-opus")


def test_default_is_refused_at_set_and_judged_by_real_repo_at_resolve(env):
    _co, fm = env(ALL_EXCEPT)
    con = fm.connect()
    with pytest.raises(fm.PolicyRefused):
        fm.set_runner(con, "default", "implementer", "sub-opus")
    con.execute("INSERT INTO repo_model (repo, position, ordinal, runner, disabled) "
                "VALUES ('default','implementer',1,'sub-opus',0)")
    with pytest.raises(fm.PolicyRefused):
        fm.resolve(con, "operator/other", "implementer")
    assert fm.resolve(con, "operator/bake", "implementer") == ("sub-opus", "default")


def test_groups_by_family_and_by_provenance_match(env):
    for group in ({"families": ["fable"]}, {"provenance": ["cn-open"]}):
        pol = deny_a(model_groups={"G": group})
        _co, fm = env(pol)
        runner = "sub-fable" if "families" in group else "local-qwen"
        with pytest.raises(fm.PolicyRefused):
            fm.check_policy(runner, "implementer", "operator/a")
        fm.check_policy("sub-opus", "implementer", "operator/a")
        shutil.rmtree(_co)


def test_env_override_naming_a_denied_runner_stops_in_route_implementer(env):
    co, _fm = env(deny_a())
    orch = _load(co / "bin" / "orchestrator", "orch_co")
    cred = orch.Credential("oauth_token", "x", "x", "x") \
        if hasattr(orch, "Credential") else None
    fm = {"repo": "operator/a", "zone": "public"}
    with pytest.raises(orch.Stop, match="because"):
        orch.route_implementer(fm, cred, env={"EUNOMIA_IMPL_RUNNER": "sub-opus"})
    fm["repo"] = "operator/b"
    assert orch.route_implementer(
        fm, cred, env={"EUNOMIA_IMPL_RUNNER": "sub-opus"}).name == "sub-opus"


def test_dispatched_repo_beats_plan_front_matter(env):
    co, _fm = env(deny_a())
    orch = _load(co / "bin" / "orchestrator", "orch_co2")
    cred = orch.Credential("oauth_token", "x", "x", "x") \
        if hasattr(orch, "Credential") else None
    ov = {"EUNOMIA_IMPL_RUNNER": "sub-opus"}
    for fm in ({"zone": "public"}, {"zone": "public", "repo": "operator/b"}):
        with pytest.raises(orch.Stop, match="because"):
            orch.route_implementer(fm, cred, env=ov, repo="operator/a")
    assert orch.route_implementer({"zone": "public", "repo": "operator/a"}, cred,
                                  env=ov, repo="operator/b").name == "sub-opus"


def test_policy_check_exit_codes(env):
    co, _fm = env(deny_a())
    cli = [sys.executable, str(co / "bin" / "fleet-models"), "policy", "check"]
    ok = subprocess.run(cli + ["operator/b", "implementer", "sub-opus"],
                        capture_output=True, text=True)
    assert (ok.returncode, ok.stdout.strip()) == (0, "allowed")
    no = subprocess.run(cli + ["operator/a", "implementer", "sub-opus"],
                        capture_output=True, text=True)
    assert no.returncode == 4 and "because" in no.stdout
    show = subprocess.run([sys.executable, str(co / "bin" / "fleet-models"),
                           "policy", "show", "--json"], capture_output=True, text=True)
    # v1's output stays the bare parsed file (tests/lane/test_0155_* pins
    # this exactly); the catalog is still loaded and proven to load clean,
    # but has no group of its own to show for a v1 policy.
    assert json.loads(show.stdout) == deny_a()


# ------------------------------------------------------------------- v2 (0198)
#
# A tmp checkout carrying the real vendored catalog (so a v2 deny can name a
# real catalog group, e.g. a class-* one) plus a v2 config/model-policy.json.


def _write_v2(co, policy, extra_catalog_groups=None):
    (co / "config" / "model-policy.json").write_text(json.dumps(policy))
    if extra_catalog_groups:
        cat_path = co / "config" / "model-catalog.json"
        cat = json.loads(cat_path.read_text())
        cat["groups"].update(extra_catalog_groups)
        data = json.dumps(cat)
        cat_path.write_text(data)
        pin_path = co / "config" / "model-catalog.pin.json"
        pin = json.loads(pin_path.read_text())
        pin["sha256"] = hashlib.sha256(data.encode()).hexdigest()
        pin_path.write_text(json.dumps(pin))


@pytest.fixture
def env2(tmp_path, monkeypatch):
    monkeypatch.setenv("FLEET_DB", str(tmp_path / "fleet.db"))
    counter = [0]

    def make(policy, extra_catalog_groups=None):
        counter[0] += 1
        co = tmp_path / f"co2_{counter[0]}"
        shutil.copytree(ROOT / "bin", co / "bin",
                        ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(ROOT / "config", co / "config")
        _write_v2(co, policy, extra_catalog_groups)
        return co, _load(co / "bin" / "fleet-models", f"fm_v2_{counter[0]}")
    return make


# Real runners from bin/orchestrator, mapped onto the vendored catalog's
# class-* groups (checked once in test_runner_model_ids_match_catalog_classes
# below, so a later catalog edit that moves one is caught, not silently relied
# on).
COMPLEX = "sub-fable"     # claude-fable-5-1  -> class-complex
GENERAL = "sub-opus"      # claude-opus-5-5   -> class-general
FOCUSED = "sub-sonnet"    # claude-sonnet-5-5 -> class-focused
LIGHT = "sub-haiku"       # claude-haiku-5-5  -> class-light


def test_runner_model_ids_match_catalog_classes(tmp_path, monkeypatch):
    # Plan 0262: isolate FLEET_DB before `orchestrator` loads — `sub-fable`
    # now follows the `fable` family, and this fleet's own owner has it
    # bridged on the real `fleet.db` (measured 2026-12-02: `claude-fable-5-2`,
    # not the `claude-fable-5-1` seed this table is written against).
    monkeypatch.setenv("FLEET_DB", str(tmp_path / "fleet.db"))
    fm = _load(ROOT / "bin" / "fleet-models", "fm_class_check")
    orch = _load(ROOT / "bin" / "orchestrator", "orch_class_check")
    cat = fm.load_catalog()
    want = {COMPLEX: "class-complex", GENERAL: "class-general",
           FOCUSED: "class-focused", LIGHT: "class-light"}
    for name, cls in want.items():
        model = orch.RUNNERS[name].model
        assert model in fm._catalog_members(cat, cls), (name, model, cls)


def test_a_deny_rule_still_binds_a_follower_judged_as_its_predecessor(tmp_path, monkeypatch):
    """Plan 0262 D2: `sub-fable` bridged past the catalog is judged as the
    predecessor `claude-fable-5-1` it replaced, so a deny rule naming
    `class-complex` (which carries that predecessor) still binds it — the
    rule a bare `claude-fable-5-1` id would have bound keeps binding."""
    monkeypatch.setenv("FLEET_DB", str(tmp_path / "fleet.db"))
    fam = _load(ROOT / "bin" / "fleet-families", "fam_mp_follow")
    con = fam.connect_db(str(tmp_path / "fleet.db"))
    fam._write_family(con, "fable", "claude-fable-5-1", "2.1.301",
                      "/usr/bin/claude", None, None, "cli", 0.0)
    fam._write_family(con, "fable", "claude-fable-5-2", "2.1.301",
                      "/usr/bin/claude", None, None, "cli", 1.0)
    con.commit()
    con.close()
    orch = _load(ROOT / "bin" / "orchestrator", "orch_mp_follow")
    fm = _load(ROOT / "bin" / "fleet-models", "fm_mp_follow")
    r = orch.RUNNERS["sub-fable"]
    assert r.model == "claude-fable-5-2"
    pol = {"v": 2, "repo_groups": {"r": {"repos": ["operator/x"]}},
          "deny": [{"models": "class-complex", "repos": "r",
                   "positions": ["implementer"], "covers": "change", "why": "x"}]}
    rules = fm.matching_rules("sub-fable", "implementer", "operator/x",
                              runner=r, pol=pol, cat=fm.load_catalog())
    assert len(rules) == 1


def path_scoped_policy(repo="operator/l", deny_pos=("*",), covers="read", why="x"):
    return {"v": 2,
           "repo_groups": {
               "api": {"repos": [repo], "paths": ["api/**"]},
               "rest": {"all_except": ["api"]},
           },
           "deny": [{"models": "class-complex", "repos": "rest",
                    "positions": list(deny_pos), "covers": covers, "why": why}]}


def direct_scoped_policy(repo="operator/l", paths=("core/**",), deny_pos=("*",),
                         covers="read", why="x"):
    """A plain path-scoped group (`"pos"` rep), as opposed to
    `path_scoped_policy`'s all_except exclusion (`"neg"` rep) — the DoD's read
    rule example, `{"repos": [...], "paths": ["core/**"]}`."""
    return {"v": 2,
           "repo_groups": {"scoped": {"repos": [repo], "paths": list(paths)}},
           "deny": [{"models": "class-complex", "repos": "scoped",
                    "positions": list(deny_pos), "covers": covers, "why": why}]}


def test_shipped_policy_still_v1_and_both_lane_test_files_pass_unchanged():
    pol = json.loads((ROOT / "config" / "model-policy.json").read_text())
    assert pol["v"] == 1
    assert pol["deny"] == []
    r = subprocess.run([sys.executable, "-m", "pytest",
                       str(ROOT / "tests" / "lane" / "test_0155_model_policy.py"),
                       str(ROOT / "tests" / "lane" / "test_0155_model_policy_contract.py"),
                       "-q"], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_v1_file_with_v2_only_key_refuses_naming_v2(env2):
    pol = dict(NO_RULES)
    pol["deny"] = [{"models": "x", "repos": "y", "positions": ["*"],
                    "covers": "read", "why": "z"}]
    _co, fm = env2(pol)
    with pytest.raises(fm.PolicyRefused, match="'covers'.*v2"):
        fm.load_policy()


def test_v1_repo_group_with_v2_only_key_refuses_naming_v2(env2):
    pol = dict(NO_RULES)
    pol["repo_groups"] = {"A": {"repos": ["operator/a"], "paths": ["core/**"]}}
    _co, fm = env2(pol)
    with pytest.raises(fm.PolicyRefused, match="'paths'.*v2"):
        fm.load_policy()


def test_v1_seat_ordinal_position_refuses_naming_v2(env2):
    pol = deny_a()
    pol["deny"][0]["positions"] = ["code_reviewer#1"]
    _co, fm = env2(pol)
    with pytest.raises(fm.PolicyRefused, match="'code_reviewer#1'.*v2"):
        fm.load_policy()


def test_all_except_over_path_scoped_member(env2):
    co, fm = env2(path_scoped_policy())
    runner = _load(co / "bin" / "orchestrator", "orch_aepm").RUNNERS[COMPLEX]
    assert fm.diff_allowed(COMPLEX, "implementer", "operator/l",
                           ["core/x.java"], runner=runner) is not None
    result = fm.diff_allowed(COMPLEX, "implementer", "operator/l",
                             ["core/x.java"], runner=runner)
    assert result[1] == "core/x.java"
    assert fm.diff_allowed(COMPLEX, "implementer", "operator/l",
                           ["api/y.py"], runner=runner) is None
    # covers="read" (this helper's default): the deny binds all work on the
    # repository whatever paths it touches, so every one of these raises,
    # including paths that only touch the excluded "api" member.
    for paths in (None, ["core/**"], ["api/**"]):
        with pytest.raises(fm.PolicyRefused):
            if paths is None:
                fm.check_policy(COMPLEX, "code_reviewer", "operator/l", runner=runner)
            else:
                fm.check_policy(COMPLEX, "code_reviewer", "operator/l", runner=runner,
                                paths=paths)


def test_all_except_over_path_scoped_member_change_rule_respects_paths(env2):
    """Unlike a `read` rule, a `change` rule on `rest` is judged against the
    given `paths`: declared work on `api/**` (the excluded member's own
    paths) is not held to it, but work on `core/**`, or with unknown paths,
    is."""
    co, fm = env2(path_scoped_policy(covers="change", why="change deny"))
    runner = _load(co / "bin" / "orchestrator", "orch_aepm_change").RUNNERS[COMPLEX]
    with pytest.raises(fm.PolicyRefused):
        fm.check_policy(COMPLEX, "code_reviewer", "operator/l", runner=runner)
    with pytest.raises(fm.PolicyRefused):
        fm.check_policy(COMPLEX, "code_reviewer", "operator/l", runner=runner,
                        paths=["core/**"])
    fm.check_policy(COMPLEX, "code_reviewer", "operator/l", runner=runner,
                    paths=["api/**"])  # allowed, no raise


def test_set_refuses_seat_one_and_allows_seat_two(env2):
    policy = {"v": 2, "repo_groups": {"r": {"repos": ["operator/l"]}},
             "deny": [{"models": "class-complex", "repos": "r",
                      "positions": ["code_reviewer#1"], "covers": "change",
                      "why": "seat 1 only"}]}
    co, fm = env2(policy)
    con = fm.connect()
    with pytest.raises(fm.PolicyRefused, match="seat 1 only"):
        fm.set_runner(con, "operator/l", "code_reviewer", COMPLEX)
    ordinal, changed = fm.set_runner(con, "operator/l", "code_reviewer", LIGHT)
    assert (ordinal, changed) == (1, True)
    ordinal2, changed2 = fm.set_runner(con, "operator/l", "code_reviewer", COMPLEX)
    assert (ordinal2, changed2) == (2, True)


def test_read_rule_denied_paths_and_diff_allowed(env2):
    co, fm = env2(direct_scoped_policy(covers="read", why="reads core"))
    orch = _load(co / "bin" / "orchestrator", "orch_rrdp")
    runner = orch.RUNNERS[COMPLEX]
    dp = fm.denied_paths(COMPLEX, "code_reviewer", "operator/l", runner=runner)
    assert "core/**" in dp["read"]
    assert "core/**" in dp["change"]
    assert fm.diff_allowed(COMPLEX, "code_reviewer", "operator/l",
                           ["core/a/B.java"], runner=runner) is not None
    assert fm.diff_allowed(COMPLEX, "code_reviewer", "operator/l",
                           ["api/x.py"], runner=runner) is None
    # A read deny binds all work on its repository, whatever paths that work
    # touches (ADR-0031 §2 as amended) — check_policy refuses it however the
    # `paths` argument reads, including paths that do not themselves touch
    # core/**, because the model would still be shown core/** on this task.
    for paths in (["api/**"], ["core/**"]):
        with pytest.raises(fm.PolicyRefused):
            fm.check_policy(COMPLEX, "code_reviewer", "operator/l", runner=runner,
                            paths=paths)
    with pytest.raises(fm.PolicyRefused):
        fm.check_policy(COMPLEX, "code_reviewer", "operator/l", runner=runner)


def test_declared_glob_overlap(env2):
    co, fm = env2(NO_RULES)
    for other in ("core/src/x/**", "**/*.java", "c*/**"):
        assert fm._globs_overlap("core/**", other)


def test_whole_repo_and_path_rule_both_match_and_both_named(env2):
    policy = {"v": 2, "repo_groups": {
                  "whole": {"repos": ["operator/l"]},
                  "scoped": {"repos": ["operator/l"], "paths": ["core/**"]}},
             "deny": [
                  {"models": "class-complex", "repos": "whole", "positions": ["*"],
                   "covers": "change", "why": "whole rule"},
                  {"models": "class-complex", "repos": "scoped", "positions": ["*"],
                   "covers": "change", "why": "scoped rule"}]}
    co, fm = env2(policy)
    orch = _load(co / "bin" / "orchestrator", "orch_both")
    runner = orch.RUNNERS[COMPLEX]
    rules = fm.matching_rules(COMPLEX, "implementer", "operator/l",
                              paths=["core/**"], runner=runner)
    whys = {r["why"] for r in rules}
    assert whys == {"whole rule", "scoped rule"}


def test_whole_repo_rule_matches_even_with_an_empty_paths_list(env2):
    """A whole-repository rule needs no paths to judge — passing an empty
    (but not ALL) `paths` list must not make it look unmatched."""
    policy = {"v": 2, "repo_groups": {"whole": {"repos": ["operator/l"]}},
             "deny": [{"models": "class-complex", "repos": "whole", "positions": ["*"],
                      "covers": "change", "why": "whole rule"}]}
    co, fm = env2(policy)
    orch = _load(co / "bin" / "orchestrator", "orch_empty_paths")
    runner = orch.RUNNERS[COMPLEX]
    rules = fm.matching_rules(COMPLEX, "implementer", "operator/l", paths=[], runner=runner)
    assert [r["why"] for r in rules] == ["whole rule"]
    with pytest.raises(fm.PolicyRefused):
        fm.check_policy(COMPLEX, "implementer", "operator/l", runner=runner, paths=[])


def test_all_except_not_fully_excluded_by_a_narrower_sibling_glob(env2):
    """`api` excludes only `api/*` (one level deep) from the all_except
    group `rest` — a declared lease glob `api/**` (any depth) is NOT fully
    covered by that narrower exclusion, so `rest`'s deny must still apply to
    work declared with that glob. Matching `api/**`'s literal `**` segment
    against the pattern `api/*` as though it were plain text wrongly said it
    was covered (review finding, 2026-11-16)."""
    policy = {"v": 2, "repo_groups": {
                  "api": {"repos": ["operator/l"], "paths": ["api/*"]},
                  "rest": {"all_except": ["api"]}},
             "deny": [{"models": "class-complex", "repos": "rest", "positions": ["*"],
                      "covers": "change", "why": "rest deny"}]}
    co, fm = env2(policy)
    orch = _load(co / "bin" / "orchestrator", "orch_narrow_except")
    runner = orch.RUNNERS[COMPLEX]
    rules = fm.matching_rules(COMPLEX, "implementer", "operator/l",
                              paths=["api/**"], runner=runner)
    assert [r["why"] for r in rules] == ["rest deny"]
    with pytest.raises(fm.PolicyRefused):
        fm.check_policy(COMPLEX, "implementer", "operator/l", runner=runner,
                        paths=["api/**"])
    # a lease glob that IS fully covered by the exclusion is not held to it
    rules2 = fm.matching_rules(COMPLEX, "implementer", "operator/l",
                               paths=["api/x.py"], runner=runner)
    assert rules2 == []


def test_v1_denied_paths_and_diff_allowed_are_all_empty(env):
    """v1 has no path-scoped groups or `covers`, so `denied_paths()` and
    `diff_allowed()` report nothing to deny — and must not raise, even with
    a deny rule present, rather than hit a KeyError on a v1 rule's missing
    `covers` key."""
    _co, fm = env(deny_a())
    assert fm.denied_paths("sub-opus", "implementer", "operator/a") == {
        "whole_repo": [], "read": [], "change": [], "rules": []}
    assert fm.diff_allowed("sub-opus", "implementer", "operator/a", ["x.py"]) is None


def test_v2_deny_rule_with_a_list_models_refuses_not_crashes(env2):
    """A deny rule's `models`/`repos` must name a single group by string —
    a list there (someone's typo) used to be passed straight into a dict
    membership test, raising a bare `TypeError: unhashable type: 'list'`
    instead of a `PolicyRefused` naming the defect."""
    policy = {"v": 2, "repo_groups": {"r": {"repos": ["operator/l"]}},
             "deny": [{"models": ["class-complex"], "repos": "r", "positions": ["*"],
                      "covers": "change", "why": "x"}]}
    _co, fm = env2(policy)
    with pytest.raises(fm.PolicyRefused, match="must be a string"):
        fm.load_policy()


def test_v1_deny_rule_with_a_list_repos_refuses_not_crashes(env):
    policy = {"v": 1, "model_groups": {"G": {"runners": ["sub-opus"]}},
             "repo_groups": {"A": {"repos": ["operator/a"]}},
             "deny": [{"models": "G", "repos": ["A"], "positions": ["*"], "why": "x"}]}
    _co, fm = env(policy)
    with pytest.raises(fm.PolicyRefused, match="must be a string"):
        fm.load_policy()


def test_catalog_model_with_a_list_family_refuses_not_crashes(env2):
    policy = {"v": 2, "repo_groups": {"r": {"repos": ["operator/l"]}}, "deny": []}
    co, fm = env2(policy)
    cat_path = co / "config" / "model-catalog.json"
    cat = json.loads(cat_path.read_text())
    cat["models"]["bad-model-99"] = {"family": ["claude"], "provenance": "us-hosted"}
    data = json.dumps(cat)
    cat_path.write_text(data)
    pin_path = co / "config" / "model-catalog.pin.json"
    pin = json.loads(pin_path.read_text())
    pin["sha256"] = hashlib.sha256(data.encode()).hexdigest()
    pin_path.write_text(json.dumps(pin))
    with pytest.raises(fm.PolicyRefused, match="must be a string"):
        fm.load_catalog()


def test_denied_paths_and_check_policy_both_ignore_a_read_rules_paths(env2):
    """`denied_paths()` never takes the work's own paths at all (plan 0198
    D6); `check_policy`'s `paths` argument exists for a `change` rule, but a
    `read` rule ignores it too — a read deny binds all work on its
    repository regardless (ADR-0031 §2 as amended)."""
    co, fm = env2(direct_scoped_policy(covers="read", why="no view"))
    orch = _load(co / "bin" / "orchestrator", "orch_view")
    runner = orch.RUNNERS[COMPLEX]
    dp = fm.denied_paths(COMPLEX, "code_reviewer", "operator/l", runner=runner)
    assert dp["read"] == ["core/**"]
    with pytest.raises(fm.PolicyRefused):
        fm.check_policy(COMPLEX, "code_reviewer", "operator/l", runner=runner,
                        paths=["api/**"])


def test_implementer_ignores_path_scoped_other_positions_refuse(env2):
    policy = path_scoped_policy(deny_pos=("*",), covers="change", why="scoped deny")
    co, fm = env2(policy)
    con = fm.connect()
    fm.set_runner(con, "operator/l", "implementer", COMPLEX)
    with pytest.raises(fm.PolicyRefused):
        fm.set_runner(con, "operator/l", "code_reviewer", COMPLEX)


def test_implementer_is_not_exempt_from_a_path_scoped_read_rule(env2):
    """Unlike a `change` rule, a path-scoped `read` rule needs no paths to
    judge, so there is nothing for the implementer's own spawn check (plan
    0199) to defer to — `set` refuses it at `implementer` too."""
    policy = path_scoped_policy(deny_pos=("*",), covers="read", why="scoped read deny")
    co, fm = env2(policy)
    con = fm.connect()
    with pytest.raises(fm.PolicyRefused):
        fm.set_runner(con, "operator/l", "implementer", COMPLEX)


def test_minimum_class_deny_at_seats(env2):
    policy = {"v": 2, "repo_groups": {"r": {"repos": ["operator/l"]}},
             "deny": [{"models": "not-complex", "repos": "r",
                      "positions": ["plan_reviewer#1", "code_reviewer#1"],
                      "covers": "change", "why": "min class complex"}]}
    co, fm = env2(policy, extra_catalog_groups={
        "not-complex": {"all_except": ["class-complex"]}})
    orch = _load(co / "bin" / "orchestrator", "orch_minclass")
    uncatalogued = type("R", (), {"model": "no-such-model-at-all"})()
    for pos in ("plan_reviewer", "code_reviewer"):
        with pytest.raises(fm.PolicyRefused):
            fm.check_policy(LIGHT, pos, "operator/l", runner=orch.RUNNERS[LIGHT], ordinal=1)
        with pytest.raises(fm.PolicyRefused):
            fm.check_policy("uncatalogued", pos, "operator/l", runner=uncatalogued, ordinal=1)
        fm.check_policy(COMPLEX, pos, "operator/l", runner=orch.RUNNERS[COMPLEX], ordinal=1)
        fm.check_policy(LIGHT, pos, "operator/l", runner=orch.RUNNERS[LIGHT], ordinal=2)


def test_bad_position_entries_refused_at_load(env2):
    for bad in ("implementer#1", "code_reviewer#0", "code_reviewer#x"):
        policy = {"v": 2, "repo_groups": {"r": {"repos": ["operator/l"]}},
                 "deny": [{"models": "class-complex", "repos": "r",
                          "positions": [bad], "covers": "change", "why": "x"}]}
        _co, fm = env2(policy)
        with pytest.raises(fm.PolicyRefused, match="position"):
            fm.load_policy()


def test_tier_and_critical_globs(env2):
    policy = {"v": 2, "repo_groups": {
                  "critical-whole": {"repos": ["operator/c"], "critical": True},
                  "tiered": {"repos": ["operator/c"], "paths": ["core/**"], "tier": 3}},
             "deny": []}
    _co, fm = env2(policy)
    assert fm.critical_globs("operator/c") == [("critical-whole", "**")]
    assert fm.tier_groups("operator/c") == [("tiered", 3, ["core/**"])]


def test_tier_out_of_range_and_critical_not_boolean_and_paths_on_all_except_refuse(env2):
    for bad_body, needle in (
        ({"repos": ["operator/c"], "tier": 4}, "tier"),
        ({"repos": ["operator/c"], "critical": "yes"}, "critical"),
    ):
        policy = {"v": 2, "repo_groups": {"g": bad_body}, "deny": []}
        _co, fm = env2(policy)
        with pytest.raises(fm.PolicyRefused, match=needle):
            fm.load_policy()
    policy = {"v": 2, "repo_groups": {"g1": {"repos": ["operator/c"]},
                                      "g2": {"all_except": ["g1"], "paths": ["x/**"]}},
             "deny": []}
    _co, fm = env2(policy)
    with pytest.raises(fm.PolicyRefused, match="mixes all_except"):
        fm.load_policy()


@pytest.mark.parametrize("bad_glob", ["", "/abs", "a/./b", "a/../b", 'a"b', "a\\b"])
def test_bad_glob_shapes_refused(env2, bad_glob):
    policy = {"v": 2, "repo_groups": {"g": {"repos": ["operator/c"], "paths": [bad_glob]}},
             "deny": []}
    _co, fm = env2(policy)
    with pytest.raises(fm.PolicyRefused, match="glob"):
        fm.load_policy()


def test_uncatalogued_runner_refused_by_rule_on_any_group(env2):
    policy = {"v": 2, "repo_groups": {"r": {"repos": ["operator/l"]}},
             "deny": [{"models": "class-complex", "repos": "r", "positions": ["*"],
                      "covers": "change", "why": "x"}]}
    _co, fm = env2(policy)
    stub = type("R", (), {"model": "no-such-model-at-all"})()
    with pytest.raises(fm.PolicyRefused):
        fm.check_policy("stub", "implementer", "operator/l", runner=stub)


def test_cli_policy_check_denied_diff(env2):
    co, fm = env2(direct_scoped_policy(covers="read", why="cli test"))
    bin_fm = str(co / "bin" / "fleet-models")

    def run(*args):
        return subprocess.run([sys.executable, bin_fm, *args], capture_output=True, text=True)

    # covers="read": every one of these is denied, whatever --path says,
    # because a read deny binds all work on its repository regardless.
    for path_args in (["--path", "api/**"], ["--path", "core/**"], []):
        no = run("policy", "check", "operator/l", "code_reviewer", COMPLEX, *path_args)
        assert no.returncode == 4 and "denied:" in no.stdout

    denied = run("policy", "denied", "operator/l", "code_reviewer", COMPLEX, "--json")
    assert denied.returncode == 0
    payload = json.loads(denied.stdout)
    assert "core/**" in payload["read"]

    files = co / "files.txt"
    files.write_text("api/x.py\ncore/a/B.java\n")
    diff = run("policy", "diff", "operator/l", "code_reviewer", COMPLEX,
              "--files-from", str(files))
    assert diff.returncode == 4 and "core/a/B.java" in diff.stdout

    diff_stdin_allowed = subprocess.run(
        [sys.executable, bin_fm, "policy", "diff", "operator/l", "code_reviewer",
         COMPLEX, "--files-from", "-"],
        input="api/x.py\n", capture_output=True, text=True)
    assert (diff_stdin_allowed.returncode,
           diff_stdin_allowed.stdout.strip()) == (0, "allowed")
    diff_stdin_denied = subprocess.run(
        [sys.executable, bin_fm, "policy", "diff", "operator/l", "code_reviewer",
         COMPLEX, "--files-from", "-"],
        input="api/x.py\ncore/a/B.java\n", capture_output=True, text=True)
    assert diff_stdin_denied.returncode == 4 and "core/a/B.java" in diff_stdin_denied.stdout

    show = run("policy", "show", "--json")
    assert show.returncode == 0
    shown = json.loads(show.stdout)
    assert shown["policy"]["v"] == 2
    assert "class-complex" in shown["catalog_groups"]

    bad_cat = co / "config" / "model-catalog.json"
    bad_cat.write_text("{not json")
    broken = run("policy", "check", "operator/l", "code_reviewer", COMPLEX)
    assert broken.returncode == 1
    broken_show = run("policy", "show", "--json")
    assert broken_show.returncode == 1


@pytest.mark.skip(reason="the cut's name map rewrites the sha256-pinned model catalog")
def test_v1_policy_show_still_proves_the_catalog_loads(env):
    """`policy show --json` reads and validates the catalog even while the
    shipped policy is v1 (plan 0198 D7) — a broken catalog still refuses
    the command, even though v1's own output has no catalog group to show."""
    co, fm = env(deny_a())
    bad_cat = co / "config" / "model-catalog.json"
    bad_cat.write_text("{not json")
    r = subprocess.run([sys.executable, str(co / "bin" / "fleet-models"),
                       "policy", "show", "--json"], capture_output=True, text=True)
    assert r.returncode == 1
    assert "modeltiers" in r.stderr

"""Plan 0234: `fleet-models tiers` answers which of the owner's four
complexity tiers (Complex, General, Focused, Light; operator/modeltiers's
`class-*` groups) each `RUNNERS` entry is in, from the vendored, hash-pinned
`config/model-catalog.json` alone.

Deviation from the plan's literal Definition of done, noted here rather than
silently: the plan names `sub-sonnet-5` (`claude-sonnet-5`) as the
unclassified example. operator/modeltiers PR #12 (commit 549c532,
2026-11-15), merged after this plan was authored (its own "Why" cites
2026-11-13 and 2026-11-15), moved `claude-sonnet-5` into `class-focused`.
The vendored copy here is pinned at that same commit (208d091, the current
modeltiers `main`), so `claude-sonnet-5` is classified now — see
`test_sub_sonnet_5_is_focused_not_unclassified` below, which asserts the
true current state, and `test_an_unclassified_runner_is_listed_separately`,
which demonstrates the "unclassified" behaviour with a model that genuinely
has none (`meta/muse-spark-open-20261015`). This changes no production
code: `tiers()` and `tier_of_runner()` read whatever the vendored catalog
says, generically.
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


def _load(path, name):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


@pytest.fixture
def fm(tmp_path, monkeypatch):
    # Plan 0262: isolate FLEET_DB before `orchestrator` is loaded (directly
    # here, and transitively through `fm._load_orchestrator()`) — a Claude
    # runner that follows a family reads this host's REAL `fleet.db`
    # otherwise, and this fleet's own owner has bridged `fable` on it
    # (measured 2026-12-02: `claude-fable-5-2`, not the `claude-fable-5-1`
    # seed these tests are written against).
    monkeypatch.setenv("FLEET_DB", str(tmp_path / "fleet.db"))
    return _load(ROOT / "bin" / "fleet-models", "fm_tiers")


@pytest.fixture
def orch(tmp_path, monkeypatch):
    monkeypatch.setenv("FLEET_DB", str(tmp_path / "fleet.db"))
    return _load(ROOT / "bin" / "orchestrator", "orch_tiers")


# --------------------------------------------------- against the shipped catalog


def test_four_tiers_nonempty_and_in_catalog_order(fm):
    result = fm.tiers()
    cat = fm.load_catalog()
    for tier in fm.TIER_ORDER:
        members = result["tiers"][tier]
        assert members
        assert [m["model"] for m in members] == cat["groups"][f"class-{tier}"]["models"]


def test_sub_opus_5_5_is_general(fm, orch):
    assert fm.tier_of_runner(orch.RUNNERS["sub-opus-5-5"]) == "general"


def test_sub_sonnet_is_focused_via_claude_sonnet_5_5(fm, orch):
    r = orch.RUNNERS["sub-sonnet"]
    assert r.model == "claude-sonnet-5-5"
    assert fm.tier_of_runner(r) == "focused"


def test_hosted_glm_5_3_is_complex_and_last(fm, orch):
    r = orch.RUNNERS["hosted-glm-5.3"]
    assert fm.tier_of_runner(r) == "complex"
    result = fm.tiers()
    assert result["tiers"]["complex"][-1]["model"] == r.model


def test_sub_sonnet_5_is_focused_not_unclassified(fm, orch):
    """See module docstring: modeltiers PR #12 reclassified
    `claude-sonnet-5` after this plan's DoD was written."""
    r = orch.RUNNERS["sub-sonnet-5"]
    assert r.model == "claude-sonnet-5"
    assert fm.tier_of_runner(r) == "focused"


def test_an_unclassified_runner_is_listed_separately(fm, orch):
    r = orch.RUNNERS["hosted-muse-spark-open"]
    assert fm.tier_of_runner(r) is None
    result = fm.tiers()
    assert {"runner": "hosted-muse-spark-open", "model": r.model} in result["unclassified"]
    for tier in fm.TIER_ORDER:
        assert r.model not in [m["model"] for m in result["tiers"][tier]]


def test_a_follower_past_the_catalog_is_listed_under_its_predecessors_tier(
        fm, orch, tmp_path, monkeypatch):
    """Plan 0262 D2: `sub-fable` bridged to a version the catalog has not
    met yet is judged as the predecessor it replaced — listed under that
    predecessor's tier with an `"as"` key, never `unclassified`."""
    monkeypatch.setenv("FLEET_DB", str(tmp_path / "fleet.db"))
    fam = _load(ROOT / "bin" / "fleet-families", "fam_tiers")
    con = fam.connect_db(str(tmp_path / "fleet.db"))
    fam._write_family(con, "fable", "claude-fable-5-1", "2.1.301",
                      "/usr/bin/claude", None, None, "cli", 0.0)
    fam._write_family(con, "fable", "claude-fable-5-3", "2.1.301",
                      "/usr/bin/claude", None, None, "cli", 1.0)
    con.commit()
    con.close()
    orch2 = _load(ROOT / "bin" / "orchestrator", "orch_tiers_bridged")
    r = orch2.RUNNERS["sub-fable"]
    assert r.model == "claude-fable-5-3"
    fm2 = _load(ROOT / "bin" / "fleet-models", "fm_tiers_bridged")
    assert fm2.tier_of_runner(r) == "complex"
    result = fm2.tiers()
    complex_member = next(m for m in result["tiers"]["complex"]
                          if m["model"] == "claude-fable-5-1")
    assert {"runner": "sub-fable", "as": "claude-fable-5-1"} in complex_member["runners"]
    assert all(u["runner"] != "sub-fable" for u in result["unclassified"])


def test_catalog_member_with_no_runner_is_listed_with_empty_runners(fm):
    result = fm.tiers()
    general = {m["model"]: m["runners"] for m in result["tiers"]["general"]}
    assert "gpt-6.1-sol" in general
    assert general["gpt-6.1-sol"] == []


def test_tier_of_runner_agrees_with_tiers_for_every_runner(fm, orch):
    result = fm.tiers()
    model_to_tier = {m["model"]: tier for tier in fm.TIER_ORDER
                     for m in result["tiers"][tier]}
    for runner in orch.RUNNERS.values():
        assert fm.tier_of_runner(runner) == model_to_tier.get(runner.model)


def test_json_catalog_block_matches_the_pin(fm):
    result = fm.tiers()
    pin = json.loads((ROOT / "config" / "model-catalog.pin.json").read_text())
    assert result["catalog"] == {"commit": pin["commit"], "sha256": pin["sha256"]}


def test_cli_tiers_json_exits_0():
    r = subprocess.run([sys.executable, str(ROOT / "bin" / "fleet-models"), "tiers", "--json"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert set(out["tiers"]) == set(("complex", "general", "focused", "light"))


def test_cli_tiers_text_exits_0_and_lists_unclassified():
    r = subprocess.run([sys.executable, str(ROOT / "bin" / "fleet-models"), "tiers"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert "unclassified: hosted-muse-spark-open" in r.stdout


# ------------------------------------------------------------- against a tmp copy


def _checkout(tmp_path, catalog_bytes, pin_bytes):
    """A copy of bin/ and config/, with the catalog and pin overridden."""
    shutil.copytree(ROOT / "bin", tmp_path / "bin",
                    ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(ROOT / "config", tmp_path / "config")
    (tmp_path / "config" / "model-catalog.json").write_bytes(catalog_bytes)
    (tmp_path / "config" / "model-catalog.pin.json").write_bytes(pin_bytes)
    return tmp_path


def _pin_for(data):
    return json.dumps({"repo": "operator/modeltiers", "commit": "a" * 40,
                       "sha256": hashlib.sha256(data).hexdigest()}).encode()


_MINIMAL_CATALOG = {
    "v": 1,
    "models": {
        "model-a": {"family": "fam", "provenance": "us-hosted"},
        "model-b": {"family": "fam", "provenance": "us-hosted"},
    },
    "groups": {
        "class-complex": {"families": [], "models": ["model-a"], "provenance": []},
        "class-general": {"families": [], "models": [], "provenance": []},
        "class-focused": {"families": [], "models": [], "provenance": []},
        "class-light": {"families": [], "models": ["model-b"], "provenance": []},
    },
}


def test_cli_catalog_byte_mismatch_exits_2(tmp_path):
    data = json.dumps(_MINIMAL_CATALOG).encode()
    pin = _pin_for(b"not the real bytes")
    co = _checkout(tmp_path, data, pin)
    r = subprocess.run([sys.executable, str(co / "bin" / "fleet-models"), "tiers"],
                       capture_output=True, text=True)
    assert r.returncode == 2
    assert "sha256" in r.stderr


def test_cli_malformed_catalog_exits_2(tmp_path):
    data = b"{not json"
    pin = _pin_for(data)
    co = _checkout(tmp_path, data, pin)
    r = subprocess.run([sys.executable, str(co / "bin" / "fleet-models"), "tiers"],
                       capture_output=True, text=True)
    assert r.returncode == 2
    assert "not valid JSON" in r.stderr


def test_cli_model_in_two_class_groups_exits_2(tmp_path):
    dup = json.loads(json.dumps(_MINIMAL_CATALOG))
    dup["groups"]["class-general"]["models"] = ["model-a"]  # also in class-complex
    data = json.dumps(dup).encode()
    pin = _pin_for(data)
    co = _checkout(tmp_path, data, pin)
    r = subprocess.run([sys.executable, str(co / "bin" / "fleet-models"), "tiers"],
                       capture_output=True, text=True)
    assert r.returncode == 2
    assert "model-a" in r.stderr

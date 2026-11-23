"""Tests for config/model-catalog.json, its pin, and fleet-models' D2 loader
(plan 0198).

Each test runs against a copy of bin/ with its own config/ beside it, because
fleet-models reads the catalog from its own checkout and from nowhere else.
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


def _write_pin(path, data):
    sha = hashlib.sha256(data if isinstance(data, bytes) else data.encode()).hexdigest()
    (path.parent / "model-catalog.pin.json").write_text(
        json.dumps({"repo": "operator/modeltiers", "commit": "a" * 40, "sha256": sha}))


def _checkout(tmp_path, catalog, pin=True):
    """A tmp checkout: a copy of bin/, config/model-policy.json, and a catalog
    (a dict, raw string, or None for no file) with a matching pin, unless
    `pin` is False (to test a pin defect) or "mismatch" (a sha that is wrong)."""
    shutil.copytree(ROOT / "bin", tmp_path / "bin",
                    ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(ROOT / "config", tmp_path / "config")
    cat_path = tmp_path / "config" / "model-catalog.json"
    cat_path.unlink()
    (tmp_path / "config" / "model-catalog.pin.json").unlink()
    if catalog is None:
        pin = False
    else:
        data = catalog if isinstance(catalog, str) else json.dumps(catalog)
        cat_path.write_bytes(data.encode())
        if pin == "mismatch":
            _write_pin(cat_path, b"not the real bytes")
        elif pin:
            _write_pin(cat_path, data)
    return tmp_path


BASE = {
    "v": 1,
    "models": {
        "alpha-1-a": {"family": "alpha", "provenance": "us-hosted"},
        "beta-1-b": {"family": "beta", "provenance": "us-open"},
        "beta-2-c": {"family": "beta", "provenance": "cn-open"},
        "gamma-1-d": {"family": "gamma", "provenance": "routed-hosted"},
    },
    "groups": {
        "by-id": {"families": [], "models": ["gamma-1-d"], "provenance": []},
        "by-family": {"families": ["beta"], "models": [], "provenance": []},
        "by-class": {"families": [], "models": [], "provenance": ["us-hosted"]},
        "not-by-id": {"all_except": ["by-id"]},
    },
}


def catalog(**over):
    import copy
    d = copy.deepcopy(BASE)
    d.update(over)
    return d


@pytest.fixture
def env(tmp_path):
    counter = [0]

    def make(cat, pin=True):
        counter[0] += 1
        co = _checkout(tmp_path / f"co{counter[0]}", cat, pin)
        return co, _load(co / "bin" / "fleet-models", f"fm_cat{counter[0]}")
    return make


def test_shipped_catalog_loads_through_every_check():
    """The vendored copy must pass the strict loader, not just exist (review
    7168) — the whole point of pinning by hash is that a catalog the loader
    refuses cannot ship."""
    fm = _load(ROOT / "bin" / "fleet-models", "fm_shipped_cat")
    cat = fm.load_catalog()
    assert cat["v"] == 1
    assert "class-complex" in cat["groups"]


def test_shipped_pin_names_model_catalog_and_a_commit():
    pin = json.loads((ROOT / "config" / "model-catalog.pin.json").read_text())
    assert pin["repo"] == "operator/modeltiers"
    assert len(pin["commit"]) == 40
    int(pin["commit"], 16)  # 40-hex
    data = (ROOT / "config" / "model-catalog.json").read_bytes()
    assert hashlib.sha256(data).hexdigest() == pin["sha256"]


def test_fleet_models_get_and_policy_show_exit_0_on_this_checkout():
    """review 7168: a catalog the strict loader refuses must not ship green."""
    r1 = subprocess.run([sys.executable, str(ROOT / "bin" / "fleet-models"),
                        "policy", "show", "--json"], capture_output=True, text=True)
    assert r1.returncode == 0, r1.stderr
    r2 = subprocess.run([sys.executable, str(ROOT / "bin" / "fleet-models"),
                        "get", "operator/eunomia"], capture_output=True, text=True)
    assert r2.returncode == 0, r2.stderr


def test_missing_catalog_refuses(env):
    _co, fm = env(None)
    with pytest.raises(fm.PolicyRefused, match="cannot be read"):
        fm.load_catalog()


def test_sha256_mismatch_refuses(env):
    _co, fm = env(catalog(), pin="mismatch")
    with pytest.raises(fm.PolicyRefused, match="sha256"):
        fm.load_catalog()


def test_missing_pin_refuses(env):
    _co, fm = env(catalog(), pin=False)
    with pytest.raises(fm.PolicyRefused, match="cannot be read"):
        fm.load_catalog()


def test_bad_json_refuses(env):
    _co, fm = env("{not json")
    with pytest.raises(fm.PolicyRefused, match="not valid JSON"):
        fm.load_catalog()


def test_unknown_v_refuses(env):
    _co, fm = env(catalog(v=2))
    with pytest.raises(fm.PolicyRefused, match="unknown v"):
        fm.load_catalog()


def test_unknown_top_key_refuses(env):
    _co, fm = env(dict(catalog(), extra=1))
    with pytest.raises(fm.PolicyRefused, match="unknown key 'extra'"):
        fm.load_catalog()


def test_unknown_provenance_refuses_naming_the_eight_known_classes(env):
    cat = catalog()
    cat["models"]["alpha-1-a"]["provenance"] = "nope"
    _co, fm = env(cat)
    with pytest.raises(fm.PolicyRefused, match="nope") as ei:
        fm.load_catalog()
    for cls in ("us-hosted", "us-open", "cn-open", "eu-open", "kr-open",
                "ca-open", "cn-hosted", "routed-hosted"):
        assert cls in str(ei.value)


def test_routed_hosted_and_cn_hosted_models_load(env):
    cat = catalog()
    cat["models"]["delta-1-e"] = {"family": "delta", "provenance": "cn-hosted"}
    cat["models"]["eps-1-f"] = {"family": "eps", "provenance": "routed-hosted"}
    _co, fm = env(cat)
    loaded = fm.load_catalog()
    assert loaded["models"]["delta-1-e"]["provenance"] == "cn-hosted"
    assert loaded["models"]["eps-1-f"]["provenance"] == "routed-hosted"


def test_group_mixing_all_except_with_selector_refuses(env):
    cat = catalog()
    cat["groups"]["bad"] = {"all_except": ["by-id"], "models": ["alpha-1-a"]}
    _co, fm = env(cat)
    with pytest.raises(fm.PolicyRefused, match="mixes all_except"):
        fm.load_catalog()


def test_group_naming_undefined_all_except_member_refuses(env):
    cat = catalog()
    cat["groups"]["bad"] = {"all_except": ["nowhere"]}
    _co, fm = env(cat)
    with pytest.raises(fm.PolicyRefused, match="undefined group 'nowhere'"):
        fm.load_catalog()


def test_group_naming_unknown_model_id_refuses(env):
    cat = catalog()
    cat["groups"]["bad"] = {"families": [], "models": ["nope"], "provenance": []}
    _co, fm = env(cat)
    with pytest.raises(fm.PolicyRefused, match="model 'nope'"):
        fm.load_catalog()


def test_group_naming_family_no_model_has_refuses(env):
    cat = catalog()
    cat["groups"]["bad"] = {"families": ["nope"], "models": [], "provenance": []}
    _co, fm = env(cat)
    with pytest.raises(fm.PolicyRefused, match="family 'nope'"):
        fm.load_catalog()


def test_all_except_cycle_refuses(env):
    cat = catalog()
    cat["groups"]["loop-a"] = {"all_except": ["loop-b"]}
    cat["groups"]["loop-b"] = {"all_except": ["loop-a"]}
    _co, fm = env(cat)
    with pytest.raises(fm.PolicyRefused, match="cycle"):
        fm.load_catalog()


def test_all_except_contains_a_model_added_after_the_group_was_written(env):
    _co, fm = env(catalog())
    loaded = fm.load_catalog()
    assert "beta-2-c" in fm._catalog_members(loaded, "not-by-id")
    cat2 = catalog()
    cat2["models"]["zeta-1-g"] = {"family": "zeta", "provenance": "us-hosted"}
    _co2, fm2 = env(cat2)
    loaded2 = fm2.load_catalog()
    assert "zeta-1-g" in fm2._catalog_members(loaded2, "not-by-id")


def test_all_except_empty_holds_every_catalogued_model(env):
    cat = catalog()
    cat["groups"]["everything"] = {"all_except": []}
    _co, fm = env(cat)
    loaded = fm.load_catalog()
    assert fm._catalog_members(loaded, "everything") == set(loaded["models"])


def test_uncatalogued_model_is_in_every_group(env):
    _co, fm = env(catalog())
    loaded = fm.load_catalog()
    for group in loaded["groups"]:
        assert fm._model_in_catalog_group(loaded, group, "no-such-model-anywhere")

"""Tests for `bin/fleet-tiers` (plan 0200, ADR-0031 §5): `tiers.yaml` is
generated from the model policy's repository-group tiers and checked against
it, never edited by hand.

Each test runs against a tmp copy of bin/ + config/, git-initialised and
committed, because `generate`'s `policy-commit` line names the commit that
touched `config/model-policy.json` in THIS checkout (`BIN.parent`), and a
`check` test needs a separate tmp "product" checkout to read `tiers.yaml`
from and an `origin` remote to read `owner/repo` from.
"""
import hashlib
import importlib.machinery
import importlib.util
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _load(path, name):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def _git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)


def _init_eunomia(co):
    _git(co, "init", "-q")
    _git(co, "config", "user.email", "t@example.invalid")
    _git(co, "config", "user.name", "t")
    _git(co, "add", "-A")
    _git(co, "commit", "-q", "-m", "policy")


def _write_policy(co, policy):
    (co / "config" / "model-policy.json").write_text(json.dumps(policy))


def _eunomia_checkout(tmp_path, policy, name="co"):
    """A tmp eunomia checkout: bin/ and config/ copied from ROOT, the policy
    replaced and committed. Returns `(path, fleet-tiers module)`."""
    co = tmp_path / name
    shutil.copytree(ROOT / "bin", co / "bin",
                    ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(ROOT / "config", co / "config")
    _write_policy(co, policy)
    _init_eunomia(co)
    tiers = _load(co / "bin" / "fleet-tiers", f"ft_{name}")
    return co, tiers


def _product_checkout(tmp_path, name, origin, tiers_yaml=None):
    prod = tmp_path / name
    prod.mkdir()
    _git(prod, "init", "-q")
    _git(prod, "remote", "add", "origin", origin)
    if tiers_yaml is not None:
        (prod / "tiers.yaml").write_text(tiers_yaml)
    return prod


WHOLE_AND_SCOPED = {
    "v": 2,
    "repo_groups": {
        "whole": {"repos": ["operator/l"], "tier": 1},
        "core": {"repos": ["operator/l"], "paths": ["core/**"], "tier": 2},
    },
    "deny": [],
}


# --------------------------------------------------------------------------
# D1 — generate

def test_generate_prints_header_and_body(tmp_path):
    co, tiers = _eunomia_checkout(tmp_path, WHOLE_AND_SCOPED)
    out = tiers.generate("operator/l")
    lines = out.splitlines(keepends=True)
    assert lines[0].rstrip("\n") == tiers.HEADER_LINE1
    commit = subprocess.run(["git", "-C", str(co), "log", "-1", "--format=%H",
                             "--", "config/model-policy.json"],
                            capture_output=True, text=True, check=True).stdout.strip()
    assert lines[1].rstrip("\n") == f"# policy-commit: {commit}"
    body = "".join(lines[3:])
    assert hashlib.sha256(body.encode()).hexdigest() == \
        re.match(r"# body-sha256: ([0-9a-f]{64})", lines[2]).group(1)
    assert body == 'default_tier: 1\n\npaths:\n  - path: "core/**"\n    tier: 2\n'


def test_generate_is_a_byte_for_byte_no_op_on_rerun(tmp_path):
    _co, tiers = _eunomia_checkout(tmp_path, WHOLE_AND_SCOPED)
    assert tiers.generate("operator/l") == tiers.generate("operator/l")


def test_glob_in_two_groups_takes_the_higher_tier(tmp_path):
    policy = {
        "v": 2,
        "repo_groups": {
            "whole": {"repos": ["operator/l"], "tier": 1},
            "a": {"repos": ["operator/l"], "paths": ["core/**"], "tier": 2},
            "b": {"repos": ["operator/l"], "paths": ["core/**"], "tier": 3},
        },
        "deny": [],
    }
    _co, tiers = _eunomia_checkout(tmp_path, policy)
    body = tiers._body_text("operator/l")
    assert body.count("core/**") == 1
    assert 'tier: 3' in body


def test_generate_refuses_with_no_whole_repo_tier_group(tmp_path):
    policy = {
        "v": 2,
        "repo_groups": {"core": {"repos": ["operator/l"], "paths": ["core/**"], "tier": 2}},
        "deny": [],
    }
    _co, tiers = _eunomia_checkout(tmp_path, policy)
    with pytest.raises(tiers.Refused, match="operator/l"):
        tiers.generate("operator/l")


def test_generate_refuses_on_a_dirty_policy_file(tmp_path):
    co, tiers = _eunomia_checkout(tmp_path, WHOLE_AND_SCOPED)
    policy = dict(WHOLE_AND_SCOPED)
    policy["repo_groups"] = dict(policy["repo_groups"])
    policy["repo_groups"]["whole"] = {"repos": ["operator/l"], "tier": 2}
    _write_policy(co, policy)  # not committed
    with pytest.raises(tiers.Refused, match="uncommitted"):
        tiers.generate("operator/l")


def test_generate_refuses_outside_a_git_repository(tmp_path):
    co = tmp_path / "co"
    shutil.copytree(ROOT / "bin", co / "bin",
                    ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(ROOT / "config", co / "config")
    _write_policy(co, WHOLE_AND_SCOPED)
    tiers = _load(co / "bin" / "fleet-tiers", "ft_no_git")
    with pytest.raises(tiers.Refused, match="not a git repository"):
        tiers.generate("operator/l")


def test_generate_writes_to_out_file(tmp_path):
    co, tiers = _eunomia_checkout(tmp_path, WHOLE_AND_SCOPED)
    out_file = co / "out.yaml"
    rc = tiers.main(["generate", "operator/l", "--out", str(out_file)])
    assert rc == 0
    assert out_file.read_text() == tiers.generate("operator/l")


def test_no_path_entries_is_an_empty_list(tmp_path):
    policy = {"v": 2, "repo_groups": {"whole": {"repos": ["operator/l"], "tier": 1}},
             "deny": []}
    _co, tiers = _eunomia_checkout(tmp_path, policy)
    assert tiers._body_text("operator/l") == "default_tier: 1\n\npaths: []\n"


# --------------------------------------------------------------------------
# D2 — check

def test_check_in_sync(tmp_path):
    co, tiers = _eunomia_checkout(tmp_path, WHOLE_AND_SCOPED)
    text = tiers.generate("operator/l")
    prod = _product_checkout(tmp_path, "prod",
                             "ssh://operator@git.example.invalid:3022/operator/l.git",
                             text)
    status, note = tiers.check(prod, "operator/l")
    assert (status, note) == ("in-sync", None)
    assert tiers.main(["check", str(prod), "--repo", "operator/l"]) == 0


def test_check_reads_repo_from_ssh_origin(tmp_path):
    co, tiers = _eunomia_checkout(tmp_path, WHOLE_AND_SCOPED)
    text = tiers.generate("operator/l")
    prod = _product_checkout(tmp_path, "prod",
                             "ssh://operator@git.example.invalid:3022/operator/l.git",
                             text)
    status, _note = tiers.check(prod)
    assert status == "in-sync"


def test_check_missing(tmp_path):
    co, tiers = _eunomia_checkout(tmp_path, WHOLE_AND_SCOPED)
    prod = _product_checkout(tmp_path, "prod",
                             "ssh://operator@git.example.invalid:3022/operator/l.git")
    status, _note = tiers.check(prod, "operator/l")
    assert status == "missing"
    assert tiers.main(["check", str(prod), "--repo", "operator/l"]) == 3


def test_check_hand_edit(tmp_path):
    co, tiers = _eunomia_checkout(tmp_path, WHOLE_AND_SCOPED)
    text = tiers.generate("operator/l")
    tampered = text.replace("tier: 2", "tier: 3")
    prod = _product_checkout(tmp_path, "prod",
                             "ssh://operator@git.example.invalid:3022/operator/l.git",
                             tampered)
    status, _note = tiers.check(prod, "operator/l")
    assert status == "hand-edit"


def test_check_header_malformed(tmp_path):
    co, tiers = _eunomia_checkout(tmp_path, WHOLE_AND_SCOPED)
    text = tiers.generate("operator/l")
    broken = "# not the right header at all\n" + "\n".join(text.splitlines()[1:]) + "\n"
    prod = _product_checkout(tmp_path, "prod",
                             "ssh://operator@git.example.invalid:3022/operator/l.git",
                             broken)
    status, _note = tiers.check(prod, "operator/l")
    assert status == "header"


def test_check_policy_drift(tmp_path):
    co, tiers = _eunomia_checkout(tmp_path, WHOLE_AND_SCOPED)
    text = tiers.generate("operator/l")
    prod = _product_checkout(tmp_path, "prod",
                             "ssh://operator@git.example.invalid:3022/operator/l.git",
                             text)
    policy = dict(WHOLE_AND_SCOPED)
    policy["repo_groups"] = dict(policy["repo_groups"])
    policy["repo_groups"]["core"] = {"repos": ["operator/l"], "paths": ["core/**"], "tier": 3}
    _write_policy(co, policy)
    _git(co, "commit", "-aqm", "raise core tier")
    status, _note = tiers.check(prod, "operator/l")
    assert status == "policy"


def test_check_in_sync_with_a_different_policy_commit_same_body(tmp_path):
    co, tiers = _eunomia_checkout(tmp_path, WHOLE_AND_SCOPED)
    text = tiers.generate("operator/l")
    prod = _product_checkout(tmp_path, "prod",
                             "ssh://operator@git.example.invalid:3022/operator/l.git",
                             text)
    policy = dict(WHOLE_AND_SCOPED)
    policy["repo_groups"] = dict(policy["repo_groups"])
    policy["repo_groups"]["unrelated"] = {"repos": ["operator/other"], "tier": 1}
    _write_policy(co, policy)
    _git(co, "commit", "-aqm", "unrelated repo group")
    status, note = tiers.check(prod, "operator/l")
    assert status == "in-sync"
    assert note is not None


def test_check_refuses_when_checkout_cannot_be_read(tmp_path):
    _co, tiers = _eunomia_checkout(tmp_path, WHOLE_AND_SCOPED)
    with pytest.raises(tiers.Refused):
        tiers.check(tmp_path / "does-not-exist", "operator/l")

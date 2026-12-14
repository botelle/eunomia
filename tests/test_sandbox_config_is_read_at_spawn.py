"""plan 0271 D5: the sandbox file is read at spawn, where a failure pages, never at
import, where it would stop every tool that loads bin/orchestrator."""
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path

import pytest

BIN = Path(__file__).resolve().parent.parent / "bin"
GOOD = json.loads((BIN.parent / "config" / "implementer-sandbox.json").read_text())


def _load(name, modname, tmp_path, monkeypatch):
    monkeypatch.setenv("FLEET_DB", str(tmp_path / "fleet.db"))
    loader = importlib.machinery.SourceFileLoader(modname, str(BIN / name))
    spec = importlib.util.spec_from_loader(modname, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


@pytest.fixture
def orch(tmp_path, monkeypatch):
    return _load("orchestrator", "orch_sandbox_spawn", tmp_path, monkeypatch)


def _cfg(tmp_path, monkeypatch, orch, cfg):
    p = tmp_path / "sandbox.json"
    p.write_text(cfg if isinstance(cfg, str) else json.dumps(cfg))
    monkeypatch.setattr(orch, "SANDBOX_CONFIG", p)
    return p


def _enabled(**over):
    cfg = json.loads(json.dumps(GOOD))
    cfg["base"]["sandbox"]["enabled"] = True
    cfg.update(over)
    return cfg


def _without(key):
    cfg = json.loads(json.dumps(GOOD))
    del cfg[key]
    return cfg


def _no_runner():
    cfg = json.loads(json.dumps(GOOD))
    del cfg["runners"]["sub-sonnet"]
    return cfg


BAD = {
    "bad JSON": "{not json",
    "not an object": "[]",
    "no base": _without("base"),
    "no runners": _without("runners"),
    "base not an object": dict(GOOD, base=[]),
    "runners not an object": dict(GOOD, runners=[]),
    "overlay not an object": dict(GOOD, runners=dict(GOOD["runners"], **{"sub-sonnet": "x"})),
    "missing runner": _no_runner(),
    "sandbox not an object": dict(GOOD, base={"sandbox": 3}),
    "allowedDomains not a list": dict(GOOD, runners=dict(
        GOOD["runners"], **{"sub-sonnet": {"allowedDomains": 5}})),
}


@pytest.mark.parametrize("why", BAD)
def test_every_shape_error_is_one_stop_naming_the_file_and_runner(
        orch, tmp_path, monkeypatch, why):
    p = _cfg(tmp_path, monkeypatch, orch, BAD[why])
    with pytest.raises(orch.Stop) as e:
        orch.sandbox_settings("sub-sonnet", p)
    assert str(p) in str(e.value) and "sub-sonnet" in str(e.value)


def test_an_unreadable_file_is_that_stop(orch, tmp_path):
    with pytest.raises(orch.Stop) as e:
        orch.sandbox_settings("sub-sonnet", tmp_path / "absent.json")
    assert "absent.json" in str(e.value) and "sub-sonnet" in str(e.value)


@pytest.mark.parametrize("why", BAD)
def test_a_spawn_with_a_bad_file_ends_in_that_stop(orch, tmp_path, monkeypatch, why):
    p = _cfg(tmp_path, monkeypatch, orch, BAD[why])
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    claude = tmp_path / "claude"
    claude.write_text("#!/bin/sh\n")
    claude.chmod(0o755)
    with pytest.raises(orch.Stop) as e:
        orch.harness_argv(orch.RUNNERS["sub-sonnet"])
    assert str(p) in str(e.value)


@pytest.mark.parametrize("name,mod", [("orchestrator", "o"), ("mopsus", "m"),
                                       ("fleet-quota", "q")])
def test_a_malformed_file_does_not_stop_an_import(name, mod, tmp_path, monkeypatch):
    # every read of the sandbox file sees malformed JSON for the whole import
    real_read = Path.read_text

    def read_text(self, *a, **k):
        if self.name == "implementer-sandbox.json":
            return "{not json"
        return real_read(self, *a, **k)
    monkeypatch.setattr(Path, "read_text", read_text)
    m = _load(name, f"import_{mod}", tmp_path, monkeypatch)
    assert m is not None


def _claude_on_path(tmp_path, monkeypatch):
    claude = tmp_path / "claude"
    claude.write_text("#!/bin/sh\n")
    claude.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")


def test_no_settings_argument_while_disabled(orch, tmp_path, monkeypatch):
    _claude_on_path(tmp_path, monkeypatch)
    for name, r in orch.RUNNERS.items():
        if r.argv and r.argv[0] == "claude":
            assert "--settings" not in orch.harness_argv(r), name


def test_settings_argument_is_passed_once_enabled(orch, tmp_path, monkeypatch):
    _claude_on_path(tmp_path, monkeypatch)
    _cfg(tmp_path, monkeypatch, orch, _enabled())
    argv = orch.harness_argv(orch.RUNNERS["sub-sonnet"])
    doc = json.loads(argv[argv.index("--settings") + 1])
    assert doc["sandbox"]["enabled"] is True
    assert argv[argv.index("--model") - 2] == "--settings"
    assert argv[-1] == orch.RUNNERS["sub-sonnet"].model

"""Tests for `bin/ownerchannel.py` (plan 0265): an owner-only command run at
a terminal borrows the installed watcher's page channel, because launchd's
plist is the only place the five variables `bin/orchestrator.notify()` reads
are set — a terminal has none of them.

`tests/conftest.py` points `FLEET_OWNER_CHANNEL_PLIST` at a path that does
not exist, so no test here can reach the real
`~/Library/LaunchAgents/org.eunomia.fleet-watch.plist`; every test that wants
a plist writes its own in `tmp_path` and names it explicitly.
"""
import importlib.machinery
import importlib.util
import os
import plistlib
import sys
from pathlib import Path

import pytest

BIN = Path(__file__).resolve().parent.parent / "bin"

FIVE = {
    "FLEET_ANGELIA_URL": "https://angelia.invented.example",
    "FLEET_ANGELIA_APP": "invented-app",
    "FLEET_ANGELIA_USER": "invented-user",
    "FLEET_ANGELIA_TOKEN_CMD": "echo invented-token",
    "FLEET_NTFY_URL": "https://ntfy.invented.example/invented-topic",
}


def _load(path=None):
    path = path or BIN / "ownerchannel.py"
    loader = importlib.machinery.SourceFileLoader("ownerchannel_t", str(path))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("ownerchannel_t", loader))
    loader.exec_module(mod)
    return mod


def _load_named(name, filename):
    loader = importlib.machinery.SourceFileLoader(name, str(BIN / filename))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(mod)
    return mod


class _TTY:
    def isatty(self):
        return True


class _PIPE:
    def isatty(self):
        return False


def _write_plist(path, env_vars):
    with open(path, "wb") as fh:
        plistlib.dump({"Label": "org.eunomia.fleet-watch", "EnvironmentVariables": env_vars}, fh)


@pytest.fixture
def mod():
    return _load()


# ----------------------------------------------------------------- adoption


def test_adopts_all_five_into_an_empty_environment(tmp_path, monkeypatch, mod):
    monkeypatch.setattr(mod.sys, "stdin", _TTY())
    plist = tmp_path / "fleet-watch.plist"
    _write_plist(plist, FIVE)
    environ = {"FLEET_OWNER_CHANNEL_PLIST": str(plist)}

    names = mod.adopt(environ)

    assert sorted(names) == sorted(FIVE)
    for key, value in FIVE.items():
        assert environ[key] == value


def test_without_a_terminal_nothing_is_read_or_set(tmp_path, monkeypatch, mod):
    monkeypatch.setattr(mod.sys, "stdin", _PIPE())
    plist = tmp_path / "fleet-watch.plist"
    _write_plist(plist, FIVE)
    environ = {"FLEET_OWNER_CHANNEL_PLIST": str(plist)}

    names = mod.adopt(environ)

    assert names == []
    assert environ == {"FLEET_OWNER_CHANNEL_PLIST": str(plist)}


@pytest.mark.parametrize("already_set", ["FLEET_ANGELIA_URL", "FLEET_NTFY_URL"])
def test_an_existing_channel_is_left_exactly_as_it_was(tmp_path, monkeypatch, mod, already_set):
    monkeypatch.setattr(mod.sys, "stdin", _TTY())
    plist = tmp_path / "fleet-watch.plist"
    _write_plist(plist, FIVE)
    environ = {"FLEET_OWNER_CHANNEL_PLIST": str(plist), already_set: "already configured"}
    before = dict(environ)

    names = mod.adopt(environ)

    assert names == []
    assert environ == before


def test_an_empty_plist_value_is_not_copied_and_a_missing_key_is_not_created(
        tmp_path, monkeypatch, mod):
    monkeypatch.setattr(mod.sys, "stdin", _TTY())
    plist = tmp_path / "fleet-watch.plist"
    partial = dict(FIVE)
    partial["FLEET_ANGELIA_APP"] = ""          # empty: not copied
    del partial["FLEET_ANGELIA_USER"]          # absent: not created
    _write_plist(plist, partial)
    environ = {"FLEET_OWNER_CHANNEL_PLIST": str(plist)}

    names = mod.adopt(environ)

    assert sorted(names) == sorted(
        {"FLEET_ANGELIA_URL", "FLEET_ANGELIA_TOKEN_CMD", "FLEET_NTFY_URL"})
    assert "FLEET_ANGELIA_APP" not in environ
    assert "FLEET_ANGELIA_USER" not in environ


# --------------------------------------------------------------- failures


def test_a_missing_plist_file_leaves_environ_unchanged_and_warns(tmp_path, monkeypatch, mod,
                                                                  capsys):
    monkeypatch.setattr(mod.sys, "stdin", _TTY())
    environ = {"FLEET_OWNER_CHANNEL_PLIST": str(tmp_path / "nope.plist")}
    before = dict(environ)

    names = mod.adopt(environ)

    assert names == []
    assert environ == before
    err = capsys.readouterr().err
    assert err.strip() == "ownerchannel: no channel adopted (no plist at the configured path)"


def test_a_file_that_is_not_a_plist_leaves_environ_unchanged_and_warns(tmp_path, monkeypatch,
                                                                       mod, capsys):
    monkeypatch.setattr(mod.sys, "stdin", _TTY())
    bad = tmp_path / "not-a-plist.plist"
    bad.write_text("this is not xml or a binary plist\n")
    environ = {"FLEET_OWNER_CHANNEL_PLIST": str(bad)}
    before = dict(environ)

    names = mod.adopt(environ)

    assert names == []
    assert environ == before
    err = capsys.readouterr().err
    assert err.startswith("ownerchannel: no channel adopted (could not read the plist (")


def test_a_plist_with_no_environment_variables_leaves_environ_unchanged_and_warns(
        tmp_path, monkeypatch, mod, capsys):
    monkeypatch.setattr(mod.sys, "stdin", _TTY())
    plist = tmp_path / "fleet-watch.plist"
    with open(plist, "wb") as fh:
        plistlib.dump({"Label": "org.eunomia.fleet-watch"}, fh)
    environ = {"FLEET_OWNER_CHANNEL_PLIST": str(plist)}
    before = dict(environ)

    names = mod.adopt(environ)

    assert names == []
    assert environ == before
    err = capsys.readouterr().err
    assert err.strip() == "ownerchannel: no channel adopted (plist has no EnvironmentVariables)"


def test_none_of_the_failures_raise(tmp_path, monkeypatch, mod):
    monkeypatch.setattr(mod.sys, "stdin", _TTY())
    for bad_path in (tmp_path / "missing.plist", tmp_path / "garbage.plist"):
        if "garbage" in bad_path.name:
            bad_path.write_text("garbage\n")
        mod.adopt({"FLEET_OWNER_CHANNEL_PLIST": str(bad_path)})   # must not raise


def test_no_stderr_line_or_return_value_carries_a_plist_value(tmp_path, monkeypatch, mod, capsys):
    monkeypatch.setattr(mod.sys, "stdin", _TTY())
    plist = tmp_path / "fleet-watch.plist"
    _write_plist(plist, FIVE)
    environ = {"FLEET_OWNER_CHANNEL_PLIST": str(plist)}

    names = mod.adopt(environ)

    err = capsys.readouterr().err
    for value in FIVE.values():
        assert value not in err
        assert value not in names


# --------------------------------------------------------- the suite guard


def test_the_suite_guard_points_adopt_at_nothing(monkeypatch, mod, capsys):
    """Definition of done item 8: with `tests/conftest.py` loaded and nothing
    else set, `FLEET_OWNER_CHANNEL_PLIST` names a path that does not exist —
    this test changes nothing about it, unlike every other test above, which
    sets its own."""
    monkeypatch.setattr(mod.sys, "stdin", _TTY())
    assert not os.path.exists(os.environ["FLEET_OWNER_CHANNEL_PLIST"])

    names = mod.adopt()

    assert names == []
    for key in FIVE:
        assert key not in os.environ
    assert "ownerchannel: no channel adopted" in capsys.readouterr().err


# ------------------------------------------------------------ the callers


def test_fleet_families_unbridge_pages_with_the_adopted_channel(tmp_path, monkeypatch):
    famod = _load_named("fleet_families_oc", "fleet-families")
    monkeypatch.setattr(famod.sys, "stdin", _TTY())
    plist = tmp_path / "fleet-watch.plist"
    _write_plist(plist, FIVE)
    monkeypatch.setenv("FLEET_OWNER_CHANNEL_PLIST", str(plist))
    for key in FIVE:
        monkeypatch.delenv(key, raising=False)

    con = famod.connect_db(str(tmp_path / "fleet.db"))
    famod._write_family(con, "fable", "claude-fable-5-1", "2.1.0", "/usr/bin/claude",
                        "claude-fable-5-2", "claude-fable-5-1", "bridge", 1000.0)
    con.commit()

    seen = {}

    class _Orch:
        def notify(self, title, body=""):
            seen.update({key: os.environ.get(key) for key in FIVE})

    rc = famod.cmd_unbridge(con, _Orch(), "fable", now=1001.0)
    con.close()

    assert rc == 0
    assert seen == FIVE


def test_fleet_credits_on_pages_with_the_adopted_channel(tmp_path, monkeypatch):
    fcmod = _load_named("fleet_credits_oc", "fleet-credits")
    monkeypatch.setenv("FLEET_DB", str(tmp_path / "fleet.db"))
    monkeypatch.setenv("EUNOMIA_FLEET_DIR", str(tmp_path))
    for key in ("FLEET_CREDITS_PER_PR_USD", "FLEET_CREDITS_MONTHLY_USD", *FIVE):
        monkeypatch.delenv(key, raising=False)
    plist = tmp_path / "fleet-watch.plist"
    _write_plist(plist, FIVE)
    monkeypatch.setenv("FLEET_OWNER_CHANNEL_PLIST", str(plist))
    monkeypatch.setattr(fcmod.sys, "stdin", _TTY())

    seen = {}
    monkeypatch.setattr(fcmod, "NOTIFY", lambda title, body: seen.update(
        {key: os.environ.get(key) for key in FIVE}))

    rc = fcmod.main(["on", "--days", "1"])

    assert rc == 0
    assert seen == FIVE


# ------------------------------------------------------- prove the alarm


_TERMINAL_CHECK = (
    "    if not sys.stdin.isatty():\n"
    "        return []\n"
)


def test_removing_the_terminal_check_would_let_a_pipe_adopt(tmp_path, monkeypatch):
    """Patch a scratch copy with the terminal check removed, and show that
    `test_without_a_terminal_nothing_is_read_or_set` above — run against the
    patched copy — fails. If this ever passes, the real test has stopped
    testing the thing it claims to."""
    source = (BIN / "ownerchannel.py").read_text(encoding="utf-8")
    assert source.count(_TERMINAL_CHECK) == 1, (
        "ownerchannel.py's terminal check has moved or changed; "
        "update _TERMINAL_CHECK before trusting this test")
    patched = tmp_path / "ownerchannel.py"
    patched.write_text(source.replace(_TERMINAL_CHECK, ""), encoding="utf-8")
    broken = _load(patched)

    monkeypatch.setattr(broken.sys, "stdin", _PIPE())
    plist = tmp_path / "fleet-watch.plist"
    _write_plist(plist, FIVE)
    environ = {"FLEET_OWNER_CHANNEL_PLIST": str(plist)}

    names = broken.adopt(environ)

    assert names != [], "the alarm did not fire: removing the terminal check changed nothing"

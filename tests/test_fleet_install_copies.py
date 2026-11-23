"""Tests for bin/fleet-install-copies (plan 0251): the one owner command
that reinstalls every root-owned file config/installed-copies.conf names,
once `check` or a page from `fleet-pin-advance` (plan 0246) says it is
behind its pin.

Reuses `_pin_repo` and the broker stubs from test_pin_advance.py -- the
same bare-origin + detached-worktree shape, so a "clean, detached pin at
origin/main" here is a real git state, not a mock.

The ownership check (`_root_locked_down`) and the one function that calls
`sudo` (`_sudo`) are replaced in every test that reaches an install call,
since the account running this suite owns its own files, never root, and
must never shell out to a real `sudo` or `/usr/bin/install` (plan 0251
section 3's own boundary).
"""
import hashlib
import importlib.machinery
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_pin_advance import _pin_repo, _vouch, _refuse_broker, _unknown_broker  # noqa: E402

BIN = Path(__file__).resolve().parent.parent / "bin"

_ENV = ("FLEET_WATCH_REPOS", "FLEET_WATCH_CAP", "FLEET_OPERATOR_UID",
        "FLEET_PR_PAGE_CAP", "FLEET_ORCHESTRATOR", "FLEET_NTFY_URL",
        "FLEET_IMPLEMENTER_UIDS", "FLEET_IMPLEMENTER_LOGINS",
        "FLEET_AGENT_ACCOUNTS", "FLEET_PINS", "FLEET_FORGEJO_URL",
        "FLEET_BROKER_SOCKET")


def _load(fleet_dir, **env):
    os.environ["EUNOMIA_FLEET_DIR"] = str(fleet_dir)
    os.environ["EUNOMIA_SESSION"] = "install-copies-test"
    os.environ.pop("EUNOMIA_LEDGER_HOST", None)
    for k in _ENV:
        os.environ.pop(k, None)
    os.environ["FLEET_SPAWN"] = "popen"
    for k, v in env.items():
        os.environ[k] = v
    loader = importlib.machinery.SourceFileLoader(
        "fleet_install_copies", str(BIN / "fleet-install-copies"))
    spec = importlib.util.spec_from_loader("fleet_install_copies", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def _allow_terminal(mod, ok=True):
    mod._terminal_ok = lambda: ok


def _allow_ownership(mod, ok=True):
    mod._root_locked_down = lambda path: ok


def _record_sudo(mod, ok=True):
    """Replaces the ONE function that ever calls `sudo` with a recorder that
    never shells out. On an install call it performs the same effect
    `/usr/bin/install` would (copies the source to the destination), so the
    post-call digest verification in `cmd_install` has something real to
    compare against. Returns the list `calls` is appended to, in order."""
    import shutil
    calls = []

    def fake(argv):
        calls.append(list(argv))
        if ok and argv[:2] == ["sudo", "/usr/bin/install"]:
            shutil.copyfile(argv[-2], argv[-1])
        return ok
    mod._sudo = fake
    return calls


def _write_conf(path, rows):
    path.write_text("\n".join(f"{p} {r} {i}" for p, r, i in rows) + "\n")


def _push_files(work, pin, files):
    """Commits `files` (rel -> content) on `work`, pushes, then moves `pin`'s
    detached HEAD to the new origin/main -- the realistic shape (commits
    reach a pin only through its own origin), keeping HEAD == origin/main
    rather than ahead of it."""
    for rel, content in files.items():
        p = work / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
    subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(work), "commit", "-qm", "files"], check=True)
    subprocess.run(["git", "-C", str(work), "push", "-q"], check=True)
    subprocess.run(["git", "-C", str(pin), "checkout", "-q", "--detach", "origin/main"],
                   check=True)


def _make_pin(tmp_path, name="origin", files=None):
    """A clean, detached pin at origin/main carrying `files` (rel -> content),
    reached through a real push -- not a direct commit in the pin -- so HEAD
    stays origin/main rather than reading as ahead of it."""
    work, pin = _pin_repo(tmp_path, name=name)
    if files:
        _push_files(work, pin, files)
    return work, pin


def _installed(tmp_path, files, name="installed"):
    d = tmp_path / name
    d.mkdir(exist_ok=True)
    for rel, content in files.items():
        p = d / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
    return d


# --- check -------------------------------------------------------------

def test_check_all_equal_prints_match_line_exits_0(tmp_path):
    _, pin = _make_pin(tmp_path, files={"a": "one\n"})
    installed = _installed(tmp_path, {"a": "one\n"})
    conf = tmp_path / "installed-copies.conf"
    _write_conf(conf, [(str(pin), "a", str(installed / "a"))])
    mod = _load(tmp_path / "fleet")
    rc = mod.cmd_check(conf)
    assert rc == 0


def test_check_lists_differing_and_missing_with_their_words_exit_1(tmp_path, capsys):
    _, pin = _make_pin(tmp_path, files={"a": "pin\n", "b": "pin\n"})
    installed = _installed(tmp_path, {"a": "old\n"})   # b is missing on this host
    conf = tmp_path / "installed-copies.conf"
    _write_conf(conf, [(str(pin), "a", str(installed / "a")),
                       (str(pin), "b", str(installed / "b"))])
    mod = _load(tmp_path / "fleet")
    rc = mod.cmd_check(conf)
    assert rc == 1
    out = capsys.readouterr().out
    assert f"{installed / 'a'} differs" in out
    assert f"{installed / 'b'} missing" in out


def test_check_malformed_config_exits_2_names_the_line(tmp_path, capsys):
    conf = tmp_path / "installed-copies.conf"
    conf.write_text("/pin a\n")   # too few fields
    mod = _load(tmp_path / "fleet")
    rc = mod.cmd_check(conf)
    assert rc == 2
    assert "installed-copies.conf:1" in capsys.readouterr().err


def test_check_pin_file_missing_says_pin_file_missing(tmp_path, capsys):
    _, pin = _make_pin(tmp_path, files={"a": "pin\n"})
    installed = _installed(tmp_path, {"a": "pin\n"})
    conf = tmp_path / "installed-copies.conf"
    _write_conf(conf, [(str(pin), "gone", str(installed / "a"))])  # rel not in pin
    mod = _load(tmp_path / "fleet")
    rc = mod.cmd_check(conf)
    assert rc == 1
    out = capsys.readouterr().out
    assert f"{installed / 'a'} pin file missing" in out


# --- install: terminal and config gates --------------------------------

def test_install_without_a_terminal_exits_2_nothing_called(tmp_path):
    mod = _load(tmp_path / "fleet")
    _allow_terminal(mod, False)
    calls = _record_sudo(mod)
    rc = mod.cmd_install(tmp_path / "installed-copies.conf")
    assert rc == 2
    assert calls == []


def test_install_malformed_config_exits_2_nothing_called(tmp_path):
    conf = tmp_path / "installed-copies.conf"
    conf.write_text("/pin a\n")
    mod = _load(tmp_path / "fleet")
    _allow_terminal(mod)
    calls = _record_sudo(mod)
    rc = mod.cmd_install(conf)
    assert rc == 2
    assert calls == []


# --- install: the happy path --------------------------------------------

def _happy_setup(tmp_path):
    work, pin = _make_pin(tmp_path, files={"a": "pin-a\n", "b": "pin-b\n"})
    installed = _installed(tmp_path, {"a": "old-a\n", "b": "old-b\n"})
    (installed / "a").chmod(0o644)
    (installed / "b").chmod(0o600)
    conf = tmp_path / "installed-copies.conf"
    _write_conf(conf, [(str(pin), "a", str(installed / "a")),
                       (str(pin), "b", str(installed / "b"))])
    mod = _load(tmp_path / "fleet")
    _allow_terminal(mod)
    _allow_ownership(mod)
    _vouch(mod)
    return mod, pin, installed, conf


def test_install_two_files_differ_clean_detached_pin_installs_both(tmp_path):
    mod, pin, installed, conf = _happy_setup(tmp_path)
    calls = _record_sudo(mod)
    rc = mod.cmd_install(conf)
    assert rc == 0
    assert calls[0] == ["sudo", "-v"]
    install_calls = calls[1:]
    assert len(install_calls) == 2
    for c in install_calls:
        assert c[:6] == ["sudo", "/usr/bin/install", "-o", "root", "-g", "wheel"]
        assert c[6] == "-m"
        assert c[8] not in (str(pin / "a"), str(pin / "b"))  # source is the copy
    modes = {c[-1]: c[7] for c in install_calls}
    assert modes[str(installed / "a")] == "0644"
    assert modes[str(installed / "b")] == "0600"


def test_sudo_v_fails_exits_2_no_install_call(tmp_path):
    mod, pin, installed, conf = _happy_setup(tmp_path)
    calls = _record_sudo(mod, ok=False)
    rc = mod.cmd_install(conf)
    assert rc == 2
    assert calls == [["sudo", "-v"]]


def test_dry_run_prints_commands_calls_nothing_exit_0(tmp_path, capsys):
    mod, pin, installed, conf = _happy_setup(tmp_path)
    calls = _record_sudo(mod)
    rc = mod.cmd_install(conf, dry_run=True)
    assert rc == 0
    assert calls == []
    out = capsys.readouterr().out
    assert "DRY-RUN" in out
    assert str(installed / "a") in out and str(installed / "b") in out


# --- install: a pin file changed after being checked --------------------

def test_a_pin_file_whose_blob_does_not_match_head_is_skipped_no_call(tmp_path):
    mod, pin, installed, conf = _happy_setup(tmp_path)
    # Mark 'a' skip-worktree and edit it -- git status stays clean, but the
    # blob at HEAD no longer matches the bytes on disk.
    subprocess.run(["git", "-C", str(pin), "update-index", "--skip-worktree", "a"],
                   check=True)
    (pin / "a").write_text("edited-after-check\n")
    calls = _record_sudo(mod)
    rc = mod.cmd_install(conf)
    assert rc == 1
    install_calls = [c for c in calls if c[:2] == ["sudo", "/usr/bin/install"]]
    assert all(str(installed / "a") != c[-1] for c in install_calls)


# --- install: file-level refusals ---------------------------------------

def test_an_unreadable_installed_file_is_skipped_no_call(tmp_path):
    _, pin = _make_pin(tmp_path, files={"a": "pin\n"})
    installed = _installed(tmp_path, {"a": "old\n"})
    (installed / "a").chmod(0o000)
    conf = tmp_path / "installed-copies.conf"
    _write_conf(conf, [(str(pin), "a", str(installed / "a"))])
    mod = _load(tmp_path / "fleet")
    _allow_terminal(mod)
    _vouch(mod)
    calls = _record_sudo(mod)
    try:
        rc = mod.cmd_install(conf)
    finally:
        (installed / "a").chmod(0o644)
    assert rc == 1
    assert calls == []


def test_a_pin_on_a_branch_is_skipped_exit_1_no_call(tmp_path):
    _, pin = _make_pin(tmp_path, name="branch", files={"a": "pin\n"})
    subprocess.run(["git", "-C", str(pin), "checkout", "-q", "-b", "wip"],
                   check=True, capture_output=True)
    installed = _installed(tmp_path, {"a": "old\n"})
    conf = tmp_path / "installed-copies.conf"
    _write_conf(conf, [(str(pin), "a", str(installed / "a"))])
    mod = _load(tmp_path / "fleet")
    _allow_terminal(mod)
    _allow_ownership(mod)
    _vouch(mod)
    calls = _record_sudo(mod)
    rc = mod.cmd_install(conf)
    assert rc == 1
    assert calls == []


def test_a_dirty_pin_is_skipped_exit_1_no_call(tmp_path):
    _, pin = _make_pin(tmp_path, name="dirty", files={"a": "pin\n"})
    (pin / "a").write_text("uncommitted\n")
    installed = _installed(tmp_path, {"a": "old\n"})
    conf = tmp_path / "installed-copies.conf"
    _write_conf(conf, [(str(pin), "a", str(installed / "a"))])
    mod = _load(tmp_path / "fleet")
    _allow_terminal(mod)
    _allow_ownership(mod)
    _vouch(mod)
    calls = _record_sudo(mod)
    rc = mod.cmd_install(conf)
    assert rc == 1
    assert calls == []


def test_a_pin_ahead_of_origin_main_is_skipped_exit_1_no_call(tmp_path):
    _, pin = _make_pin(tmp_path, name="ahead", files={"a": "pin\n"})
    subprocess.run(["git", "-C", str(pin), "commit", "--allow-empty", "-qm", "ahead"],
                   check=True)
    installed = _installed(tmp_path, {"a": "old\n"})
    conf = tmp_path / "installed-copies.conf"
    _write_conf(conf, [(str(pin), "a", str(installed / "a"))])
    mod = _load(tmp_path / "fleet")
    _allow_terminal(mod)
    _allow_ownership(mod)
    _vouch(mod)
    calls = _record_sudo(mod)
    rc = mod.cmd_install(conf)
    assert rc == 1
    assert calls == []


def test_an_unvouched_repo_is_skipped_exit_1_no_call(tmp_path):
    _, pin = _make_pin(tmp_path, name="unvouched", files={"a": "pin\n"})
    installed = _installed(tmp_path, {"a": "old\n"})
    conf = tmp_path / "installed-copies.conf"
    _write_conf(conf, [(str(pin), "a", str(installed / "a"))])
    mod = _load(tmp_path / "fleet")
    _allow_terminal(mod)
    _allow_ownership(mod)
    _refuse_broker(mod)
    calls = _record_sudo(mod)
    rc = mod.cmd_install(conf)
    assert rc == 1
    assert calls == []


def test_an_unknown_broker_verdict_skips_exit_1(tmp_path):
    _, pin = _make_pin(tmp_path, files={"a": "pin\n"})
    installed = _installed(tmp_path, {"a": "old\n"})
    conf = tmp_path / "installed-copies.conf"
    _write_conf(conf, [(str(pin), "a", str(installed / "a"))])
    mod = _load(tmp_path / "fleet")
    _allow_terminal(mod)
    _allow_ownership(mod)
    _unknown_broker(mod)
    calls = _record_sudo(mod)
    rc = mod.cmd_install(conf)
    assert rc == 1
    assert calls == []


def test_a_symlink_pin_file_and_one_resolving_outside_are_skipped(tmp_path):
    work, pin = _make_pin(tmp_path)
    outside = tmp_path / "outside.txt"
    outside.write_text("not in the pin\n")
    (work / "link_inside").symlink_to(outside)
    subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(work), "commit", "-qm", "symlink"], check=True)
    subprocess.run(["git", "-C", str(work), "push", "-q"], check=True)
    subprocess.run(["git", "-C", str(pin), "checkout", "-q", "--detach", "origin/main"],
                   check=True)
    installed = _installed(tmp_path, {"x": "old\n"})
    conf = tmp_path / "installed-copies.conf"
    _write_conf(conf, [(str(pin), "link_inside", str(installed / "x"))])
    mod = _load(tmp_path / "fleet")
    _allow_terminal(mod)
    _allow_ownership(mod)
    _vouch(mod)
    calls = _record_sudo(mod)
    rc = mod.cmd_install(conf)
    assert rc == 1
    install_calls = [c for c in calls if c[:2] == ["sudo", "/usr/bin/install"]]
    assert install_calls == []


def test_a_missing_installed_file_is_skipped_never_created(tmp_path, capsys):
    _, pin = _make_pin(tmp_path, files={"a": "pin\n"})
    installed_dir = tmp_path / "installed"
    installed_dir.mkdir()
    conf = tmp_path / "installed-copies.conf"
    _write_conf(conf, [(str(pin), "a", str(installed_dir / "a"))])
    mod = _load(tmp_path / "fleet")
    _allow_terminal(mod)
    _vouch(mod)
    calls = _record_sudo(mod)
    rc = mod.cmd_install(conf)
    assert rc == 1
    assert calls == []
    out = capsys.readouterr().out
    assert "never created here" in out


def test_an_installed_file_writable_by_group_is_skipped(tmp_path):
    _, pin = _make_pin(tmp_path, files={"a": "pin\n"})
    installed = _installed(tmp_path, {"a": "old\n"})
    (installed / "a").chmod(0o664)   # group-writable
    conf = tmp_path / "installed-copies.conf"
    _write_conf(conf, [(str(pin), "a", str(installed / "a"))])
    mod = _load(tmp_path / "fleet")
    _allow_terminal(mod)
    _vouch(mod)
    # ownership check NOT replaced -- the real predicate already refuses
    # (this suite's own uid is never root), proving a group-writable file
    # never installs even on a host where it did somehow own the file.
    calls = _record_sudo(mod)
    rc = mod.cmd_install(conf)
    assert rc == 1
    install_calls = [c for c in calls if c[:2] == ["sudo", "/usr/bin/install"]]
    assert install_calls == []


# --- install: two pins, one refused -------------------------------------

def test_two_pins_one_refused_the_other_still_installs_exit_1(tmp_path):
    _, pin1 = _make_pin(tmp_path, name="good", files={"a": "pin\n"})
    _, pin2 = _make_pin(tmp_path, name="bad", files={"f": "pin\n"})
    subprocess.run(["git", "-C", str(pin2), "checkout", "-q", "-b", "wip"],
                   check=True, capture_output=True)
    installed = _installed(tmp_path, {"a": "old\n", "b": "old\n"})
    conf = tmp_path / "installed-copies.conf"
    _write_conf(conf, [(str(pin1), "a", str(installed / "a")),
                       (str(pin2), "f", str(installed / "b"))])
    mod = _load(tmp_path / "fleet")
    _allow_terminal(mod)
    _allow_ownership(mod)
    _vouch(mod)
    calls = _record_sudo(mod)
    rc = mod.cmd_install(conf)
    assert rc == 1
    install_calls = [c for c in calls if c[:2] == ["sudo", "/usr/bin/install"]]
    assert len(install_calls) == 1
    assert install_calls[0][-1] == str(installed / "a")


# --- install: a failed verify after the call -----------------------------

def test_digest_mismatch_after_the_call_is_failed_exit_1_says_reinstall(tmp_path, capsys):
    mod, pin, installed, conf = _happy_setup(tmp_path)

    def fake_sudo(argv):
        # "Succeeds" without ever touching the real installed files, so
        # the post-call digest comparison is what catches the mismatch.
        return True
    mod._sudo = fake_sudo
    rc = mod.cmd_install(conf)
    assert rc == 1
    captured = capsys.readouterr()
    combined = (captured.out + captured.err).lower()
    assert "must be installed again" in combined or "does not match" in combined


# --- no digest ever printed ----------------------------------------------

def test_no_output_contains_a_digest(tmp_path, capsys):
    mod, pin, installed, conf = _happy_setup(tmp_path)
    _record_sudo(mod)
    mod.cmd_install(conf)
    out = capsys.readouterr().out
    assert "sha256" not in out.lower()
    digest_a = hashlib.sha256(b"pin-a\n").hexdigest()
    digest_b = hashlib.sha256(b"pin-b\n").hexdigest()
    assert digest_a not in out and digest_b not in out

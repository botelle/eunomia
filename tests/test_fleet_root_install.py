"""Tests for `bin/fleet-root-install` (plan 0254, ADR-0034).

Never runs as root, never calls `sudo` or `/usr/bin/install` for real (the
one function that runs `install` is replaced), and never fetches from a
network remote — every "clone" and "pin" below is a real, local git
repository made in a temporary directory. `require_uid` is always the
test's own uid, never 0, standing in for root's uid so the ownership logic
can be exercised without any of it actually being true.

Run: python3 -m pytest tests/test_fleet_root_install.py -q
"""
import importlib.machinery
import importlib.util
import json
import os
import stat
import subprocess
import time
from pathlib import Path

import pytest

BIN = Path(__file__).resolve().parent.parent / "bin"
GIT_BIN = "/Library/Developer/CommandLineTools/usr/bin/git"


def _load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    m = importlib.util.module_from_spec(spec)
    loader.exec_module(m)
    return m


@pytest.fixture
def mod():
    return _load("fleet_root_install_test_target", BIN / "fleet-root-install")


@pytest.fixture
def pin_advance():
    return _load("fleet_pin_advance_for_cmp", BIN / "fleet-pin-advance")


UID = os.getuid()


# --------------------------------------------------------------------------
# git fixtures -- real, local, no network

def _git(cwd, *args):
    r = subprocess.run([GIT_BIN, "-C", str(cwd)] + list(args),
                       capture_output=True, text=True)
    assert r.returncode == 0, f"{args}: {r.stderr}"
    return r.stdout


def _make_bare_and_work(tmp_path, name):
    bare = tmp_path / f"{name}.git"
    work = tmp_path / f"{name}-work"
    _git(tmp_path, "init", "--bare", str(bare))
    _git(tmp_path, "init", "-b", "main", str(work))
    _git(work, "config", "user.email", "t@example.com")
    _git(work, "config", "user.name", "t")
    _git(work, "remote", "add", "origin", str(bare))
    return bare, work


def _commit(work, files):
    for rel, content in files.items():
        p = work / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
        _git(work, "add", rel)
    _git(work, "commit", "-m", "x")
    return _git(work, "rev-parse", "HEAD").strip()


def _push(work):
    _git(work, "push", "origin", "main")


def _clone(tmp_path, bare, name):
    path = tmp_path / name
    _git(tmp_path, "clone", "--quiet", str(bare), str(path))
    return path


def _detached_pin(tmp_path, bare, name, commit):
    path = _clone(tmp_path, bare, name)
    _git(path, "checkout", "--quiet", "--detach", commit)
    return path


@pytest.fixture
def repo(tmp_path):
    """One repo: a bare origin, a `work` tree pushed to it, and a helper to
    push a second commit later. Returns (bare, work, first_commit). The
    manifest row's installed path is `/usr/local/libexec/fleet/bin/review-x`
    by default -- tests that need it relocated under a writable `fake_root`
    use `repo_with_root` instead."""
    bare, work = _make_bare_and_work(tmp_path, "repo")
    c1 = _commit(work, {
        "config/installed-copies.conf":
            f"{tmp_path}/pin reviewer-uid/review-x /usr/local/libexec/fleet/bin/review-x\n",
        "reviewer-uid/review-x": "review-x content v1\n",
    })
    _push(work)
    return bare, work, c1


@pytest.fixture
def repo_with_root(tmp_path, fake_root):
    """Like `repo`, but the manifest's installed path is under `fake_root`,
    so `do_run` can be exercised end to end against a writable stand-in for
    `/usr/local/libexec/fleet/`."""
    bare, work = _make_bare_and_work(tmp_path, "repo")
    installed = fake_root / "bin" / "review-x"
    c1 = _commit(work, {
        "config/installed-copies.conf":
            f"{tmp_path}/pin reviewer-uid/review-x {installed}\n",
        "reviewer-uid/review-x": "review-x content v1\n",
    })
    _push(work)
    return bare, work, c1, installed


# --------------------------------------------------------------------------
# D1 step 1 -- root's own configuration

def test_parse_root_config_happy_path(mod):
    text = "manifest /a\npin /p1 /c1\npin /p2 /c2\nallow /x\nallow /y\n# comment\n\n"
    manifest, pins, allow = mod.parse_root_config(text)
    assert manifest == "/a"
    assert pins == {"/p1": "/c1", "/p2": "/c2"}
    assert allow == {"/x", "/y"}


def test_parse_root_config_missing_manifest(mod):
    with pytest.raises(mod.RootConfigError, match="missing manifest row"):
        mod.parse_root_config("pin /p /c\n")


def test_parse_root_config_duplicate_manifest(mod):
    with pytest.raises(mod.RootConfigError, match="root-install.conf:2.*duplicate manifest"):
        mod.parse_root_config("manifest /a\nmanifest /b\n")


def test_parse_root_config_bad_row(mod):
    with pytest.raises(mod.RootConfigError, match="root-install.conf:1.*unrecognised"):
        mod.parse_root_config("nonsense row here\n")


def test_parse_root_config_relative_path(mod):
    with pytest.raises(mod.RootConfigError, match="absolute"):
        mod.parse_root_config("manifest relative/path\n")
    with pytest.raises(mod.RootConfigError, match="absolute"):
        mod.parse_root_config("manifest /a\npin relative /c\n")
    with pytest.raises(mod.RootConfigError, match="absolute"):
        mod.parse_root_config("manifest /a\nallow relative\n")


def test_parse_root_config_duplicate_pin(mod):
    with pytest.raises(mod.RootConfigError, match="duplicate pin path"):
        mod.parse_root_config("manifest /a\npin /p /c1\npin /p /c2\n")


def test_parse_root_config_duplicate_allow(mod):
    with pytest.raises(mod.RootConfigError, match="duplicate allow path"):
        mod.parse_root_config("manifest /a\nallow /x\nallow /x\n")


def test_owned_and_locked_down_synthetic_chain(mod, monkeypatch):
    """A synthetic lstat so the chain-to-`/` logic is exercised without any
    real file, and without this test ever needing to be root."""
    good = {
        "/fake/a/b/file": (0, 0o100600),
        "/fake/a/b": (0, 0o040700),
        "/fake/a": (0, 0o040700),
        "/fake": (0, 0o040700),
        "/": (0, 0o040755),
    }

    class _St:
        def __init__(self, uid, mode):
            self.st_uid = uid
            self.st_mode = mode

    def _fake_lstat(path):
        uid, mode = good[path]
        return _St(uid, mode)

    monkeypatch.setattr(os, "lstat", _fake_lstat)
    assert mod._owned_and_locked_down("/fake/a/b/file", require_uid=0) is True

    bad = dict(good)
    bad["/fake/a"] = (0, 0o040777)  # group+other writable partway up the chain

    def _fake_lstat_bad(path):
        uid, mode = bad[path]
        return _St(uid, mode)

    monkeypatch.setattr(os, "lstat", _fake_lstat_bad)
    assert mod._owned_and_locked_down("/fake/a/b/file", require_uid=0) is False

    wrong_owner = dict(good)
    wrong_owner["/fake/a/b/file"] = (1, 0o100600)

    def _fake_lstat_owner(path):
        uid, mode = wrong_owner[path]
        return _St(uid, mode)

    monkeypatch.setattr(os, "lstat", _fake_lstat_owner)
    assert mod._owned_and_locked_down("/fake/a/b/file", require_uid=0) is False


def test_owned_and_locked_down_missing_path(mod):
    assert mod._owned_and_locked_down("/does/not/exist/at/all", require_uid=0) is False


# --------------------------------------------------------------------------
# D1 step 3 -- the manifest, a second parser on purpose

_MANIFEST_CASES = [
    ("/pin a/b /installed/x\n", "ok"),
    ("/pin a/b\n", "bad row"),
    ("pin a/b /installed/x\n", "pin not absolute"),
    ("/pin a/b installed/x\n", "installed not absolute"),
    ("/pin ../escape /installed/x\n", "escaping .."),
    ("/pin /abs /installed/x\n", "rel starts with /"),
    ("/pin a/b /installed/x\n/pin c/d /installed/x\n", "duplicate installed"),
    ("# just a comment\n\n", "empty"),
]


@pytest.mark.parametrize("text,label", _MANIFEST_CASES)
def test_manifest_parser_matches_fleet_pin_advance(mod, pin_advance, tmp_path, text, label):
    p = tmp_path / "installed-copies.conf"
    p.write_text(text)

    def run_mine():
        return mod.parse_manifest(text)

    def run_theirs():
        return pin_advance.load_installed_copies(p)

    mine_err = theirs_err = None
    try:
        mine = run_mine()
    except mod.ManifestError as e:
        mine_err = str(e)
        mine = None
    try:
        theirs = run_theirs()
    except pin_advance.InstalledCopiesConfigError as e:
        theirs_err = str(e)
        theirs = None

    assert (mine_err is None) == (theirs_err is None), label
    if mine_err is None:
        assert mine == theirs, label


def test_manifest_parser_refuses_with_line_number(mod):
    with pytest.raises(mod.ManifestError, match="installed-copies.conf:2"):
        mod.parse_manifest("/pin a/b /installed/x\nbad row here\n")


# --------------------------------------------------------------------------
# D1 step 4 -- the pin's own HEAD, read as bytes, never by running git there

def test_read_pin_head_plain_commit(mod, tmp_path, repo):
    bare, work, c1 = repo
    pin = _detached_pin(tmp_path, bare, "pin", c1)
    commit, reason = mod.read_pin_head(str(pin))
    assert commit == c1
    assert reason is None


def test_read_pin_head_branch_ref_rejected(mod, tmp_path, repo):
    bare, work, c1 = repo
    pin = _clone(tmp_path, bare, "pin2")  # stays on branch "main"
    commit, reason = mod.read_pin_head(str(pin))
    assert commit is None
    assert reason == "pin HEAD is not a commit id"


def test_read_pin_head_worktree_gitdir_redirect(mod, tmp_path, repo):
    bare, work, c1 = repo
    wt = tmp_path / "wt-pin"
    _git(work, "worktree", "add", "--detach", str(wt), c1)
    commit, reason = mod.read_pin_head(str(wt))
    assert commit == c1
    assert reason is None


def test_read_pin_head_oversized_file(mod, tmp_path):
    pin = tmp_path / "pin"
    (pin / ".git").mkdir(parents=True)
    (pin / ".git" / "HEAD").write_text("a" * 5000)
    commit, reason = mod.read_pin_head(str(pin))
    assert commit is None and reason == "pin HEAD is not a commit id"


def test_read_pin_head_symlinked_dot_git(mod, tmp_path):
    pin = tmp_path / "pin"
    pin.mkdir()
    real_git = tmp_path / "real.git"
    real_git.mkdir()
    (real_git / "HEAD").write_text("deadbeef" * 5 + "\n")
    (pin / ".git").symlink_to(real_git)
    commit, reason = mod.read_pin_head(str(pin))
    assert commit is None and reason == "pin HEAD is not a commit id"


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs mkfifo")
def test_read_pin_head_fifo_at_dot_git_does_not_block(mod, tmp_path):
    pin = tmp_path / "pin"
    pin.mkdir()
    fifo = pin / ".git"
    os.mkfifo(str(fifo))
    commit, reason = mod.read_pin_head(str(pin))
    assert commit is None and reason == "pin HEAD is not a commit id"


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs mkfifo")
def test_read_pin_head_fifo_at_head_does_not_block(mod, tmp_path):
    pin = tmp_path / "pin"
    (pin / ".git").mkdir(parents=True)
    os.mkfifo(str(pin / ".git" / "HEAD"))
    commit, reason = mod.read_pin_head(str(pin))
    assert commit is None and reason == "pin HEAD is not a commit id"


# --------------------------------------------------------------------------
# D1 step 4 -- deciding the commit to install

def test_decide_pin_commit_no_root_clone(mod, tmp_path, repo):
    bare, work, c1 = repo
    pin = _detached_pin(tmp_path, bare, "pin", c1)
    commit, reason = mod.decide_pin_commit(str(pin), {}, {})
    assert commit is None and reason == "no root clone for this pin"


def test_decide_pin_commit_not_on_main(mod, tmp_path, repo):
    bare, work, c1 = repo
    other_bare, other_work = _make_bare_and_work(tmp_path, "other")
    off_commit = _commit(other_work, {"x": "1"})
    _push(other_work)
    pin = _detached_pin(tmp_path, other_bare, "pin", off_commit)
    clone = _clone(tmp_path, bare, "clone")
    commit, reason = mod.decide_pin_commit(str(pin), {str(pin): str(clone)}, {})
    assert commit is None and reason == "commit is not on main"


def test_decide_pin_commit_no_recorded_and_at_main_is_accepted(mod, tmp_path, repo):
    bare, work, c1 = repo
    pin = _detached_pin(tmp_path, bare, "pin", c1)
    clone = _clone(tmp_path, bare, "clone")
    commit, reason = mod.decide_pin_commit(str(pin), {str(pin): str(clone)}, {})
    assert commit == c1 and reason is None


def test_decide_pin_commit_no_recorded_and_behind_main_is_refused(mod, tmp_path, repo):
    bare, work, c1 = repo
    c2 = _commit(work, {"x": "2"})
    _push(work)
    pin = _detached_pin(tmp_path, bare, "pin", c1)  # behind main's c2
    clone = _clone(tmp_path, bare, "clone")
    commit, reason = mod.decide_pin_commit(str(pin), {str(pin): str(clone)}, {})
    assert commit is None
    assert reason == "no install recorded yet and the pin is not at main"


def test_decide_pin_commit_older_than_recorded_is_refused(mod, tmp_path, repo):
    bare, work, c1 = repo
    c2 = _commit(work, {"x": "2"})
    _push(work)
    pin = _detached_pin(tmp_path, bare, "pin", c1)
    clone = _clone(tmp_path, bare, "clone")
    commit, reason = mod.decide_pin_commit(str(pin), {str(pin): str(clone)}, {str(pin): c2})
    assert commit is None and reason == "commit is older than the last install"


def test_decide_pin_commit_descendant_of_recorded_is_accepted(mod, tmp_path, repo):
    bare, work, c1 = repo
    c2 = _commit(work, {"x": "2"})
    _push(work)
    pin = _detached_pin(tmp_path, bare, "pin", c2)
    clone = _clone(tmp_path, bare, "clone")
    commit, reason = mod.decide_pin_commit(str(pin), {str(pin): str(clone)}, {str(pin): c1})
    assert commit == c2 and reason is None


# --------------------------------------------------------------------------
# D1 step 5 -- one row

def _make_installed(tmp_path, rel="x", content="old", mode=0o644):
    d = tmp_path / "libexec"
    d.mkdir(parents=True, exist_ok=True)
    p = d / rel
    p.write_text(content)
    os.chmod(p, mode)
    return p


def test_never_installed_real_constants(mod):
    assert mod._never_installed("/usr/local/libexec/fleet/bin/fleet-secret-guard")
    assert mod._never_installed("/usr/local/libexec/fleet/INSTALLED")
    assert mod._never_installed(mod.OWN_PROGRAM_PATH)
    assert mod._never_installed("/usr/local/libexec/fleet/config/secret-patterns.conf")
    assert mod._never_installed("/usr/local/libexec/fleet/sbin/anything-else")
    assert not mod._never_installed("/usr/local/libexec/fleet/bin/review-claude")


def test_under_install_root_real_constants(mod):
    assert mod._under_install_root("/usr/local/libexec/fleet/bin/review-claude")
    assert not mod._under_install_root("/usr/local/etc/fleet/root-install.conf")
    assert not mod._under_install_root("/usr/local/libexec/fleet/../../../etc/passwd")


def test_under_install_root_symlinked_directory_escape(mod, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    fake_root = tmp_path / "fleet"
    fake_root.mkdir()
    link = fake_root / "bin"
    link.symlink_to(outside)
    assert not mod._under_install_root(str(link / "x"))


@pytest.fixture
def fake_root(tmp_path, mod, monkeypatch):
    """Relocates every "under `/usr/local/libexec/fleet/`" boundary into a
    tmp directory this test user can actually write to, so `process_row`
    and `do_run` can be exercised end to end without ever touching the
    real, root-owned install root."""
    root = tmp_path / "libexec" / "fleet"
    root.mkdir(parents=True)
    root_str = str(root) + "/"
    own = root_str + "sbin/fleet-root-install"
    monkeypatch.setattr(mod, "INSTALL_ROOT", root_str)
    monkeypatch.setattr(mod, "OWN_PROGRAM_PATH", own)
    monkeypatch.setattr(mod, "_NEVER_INSTALL_EXACT", frozenset({
        root_str + "bin/fleet-secret-guard", root_str + "INSTALLED", own}))
    monkeypatch.setattr(mod, "_NEVER_INSTALL_PREFIXES",
                        (root_str + "config/", root_str + "sbin/"))
    return root


def test_process_row_not_on_allow_list(mod, tmp_path, fake_root, repo):
    bare, work, c1 = repo
    clone = _clone(tmp_path, bare, "clone")
    installed = _make_installed(fake_root, "review-x", "old")
    row = {"rel": "config/installed-copies.conf", "installed": str(installed)}
    word = mod.process_row(row, str(clone), c1, allow=set(), require_uid=UID,
                           tmp_parent=str(tmp_path))
    assert word == "not on root's list"


def test_process_row_never_installed_even_when_allowed(mod, tmp_path, fake_root, repo):
    bare, work, c1 = repo
    clone = _clone(tmp_path, bare, "clone")
    secret_guard = fake_root / "bin" / "fleet-secret-guard"
    secret_guard.parent.mkdir(parents=True, exist_ok=True)
    secret_guard.write_text("old")
    row = {"rel": "config/installed-copies.conf", "installed": str(secret_guard)}
    allow = {str(secret_guard)}
    word = mod.process_row(row, str(clone), c1, allow=allow, require_uid=UID,
                           tmp_parent=str(tmp_path))
    assert word == "never installed by this job"


def test_process_row_outside_install_root(mod, tmp_path, fake_root, repo):
    bare, work, c1 = repo
    clone = _clone(tmp_path, bare, "clone")
    outside = tmp_path / "outside.conf"
    outside.write_text("old")
    row = {"rel": "config/installed-copies.conf", "installed": str(outside)}
    allow = {str(outside)}
    word = mod.process_row(row, str(clone), c1, allow=allow, require_uid=UID,
                           tmp_parent=str(tmp_path))
    assert word == "outside the install root"


def test_process_row_missing_installed_file(mod, tmp_path, fake_root, repo):
    bare, work, c1 = repo
    clone = _clone(tmp_path, bare, "clone")
    installed = fake_root / "bin" / "review-x"
    allow = {str(installed)}
    row = {"rel": "config/installed-copies.conf", "installed": str(installed)}
    word = mod.process_row(row, str(clone), c1, allow=allow, require_uid=UID,
                           tmp_parent=str(tmp_path))
    assert word == "missing"


def test_process_row_symlink_installed_file(mod, tmp_path, fake_root, repo):
    bare, work, c1 = repo
    clone = _clone(tmp_path, bare, "clone")
    target = _make_installed(fake_root, "real-x", "old")
    link = fake_root / "link-x"
    link.symlink_to(target)
    allow = {str(link)}
    row = {"rel": "config/installed-copies.conf", "installed": str(link)}
    word = mod.process_row(row, str(clone), c1, allow=allow, require_uid=UID,
                           tmp_parent=str(tmp_path))
    assert word == "not a regular file"


def test_process_row_not_root_owned_wrong_uid(mod, tmp_path, fake_root, repo):
    bare, work, c1 = repo
    clone = _clone(tmp_path, bare, "clone")
    installed = _make_installed(fake_root, "review-x", "old")
    allow = {str(installed)}
    row = {"rel": "config/installed-copies.conf", "installed": str(installed)}
    word = mod.process_row(row, str(clone), c1, allow=allow, require_uid=UID + 999,
                           tmp_parent=str(tmp_path))
    assert word == "not root-owned"


def test_process_row_group_writable_installed_file(mod, tmp_path, fake_root, repo):
    bare, work, c1 = repo
    clone = _clone(tmp_path, bare, "clone")
    installed = _make_installed(fake_root, "review-x", "old", mode=0o664)
    allow = {str(installed)}
    row = {"rel": "config/installed-copies.conf", "installed": str(installed)}
    word = mod.process_row(row, str(clone), c1, allow=allow, require_uid=UID,
                           tmp_parent=str(tmp_path))
    assert word == "not root-owned"


def test_process_row_not_a_file_at_this_commit(mod, tmp_path, fake_root, repo):
    bare, work, c1 = repo
    clone = _clone(tmp_path, bare, "clone")
    installed = _make_installed(fake_root, "review-x", "old")
    allow = {str(installed)}
    row = {"rel": "no/such/file", "installed": str(installed)}
    word = mod.process_row(row, str(clone), c1, allow=allow, require_uid=UID,
                           tmp_parent=str(tmp_path))
    assert word == "not a file at this commit"


def test_process_row_current_when_digest_matches(mod, tmp_path, fake_root, repo):
    bare, work, c1 = repo
    blob = (work / "reviewer-uid" / "review-x").read_text()
    clone = _clone(tmp_path, bare, "clone")
    installed = _make_installed(fake_root, "review-x", blob)
    allow = {str(installed)}
    row = {"rel": "reviewer-uid/review-x", "installed": str(installed)}
    calls = []
    word = mod.process_row(row, str(clone), c1, allow=allow, require_uid=UID,
                           run_install=lambda a: calls.append(a) or True,
                           tmp_parent=str(tmp_path))
    assert word == "current"
    assert calls == []


def test_process_row_installed_keeps_mode_and_group(mod, tmp_path, fake_root, repo):
    bare, work, c1 = repo
    clone = _clone(tmp_path, bare, "clone")
    installed = _make_installed(fake_root, "review-x", "stale content", mode=0o755)
    allow = {str(installed)}
    row = {"rel": "reviewer-uid/review-x", "installed": str(installed)}
    calls = []

    def fake_install(args):
        calls.append(args)
        # the real /usr/bin/install call is never made in tests; simulate
        # its effect so the post-install digest check can run.
        blob = (work / "reviewer-uid" / "review-x").read_text()
        Path(args[-1]).write_text(blob)
        return True

    word = mod.process_row(row, str(clone), c1, allow=allow, require_uid=UID,
                           run_install=fake_install, tmp_parent=str(tmp_path))
    assert word == "installed"
    assert len(calls) == 1
    args = calls[0]
    assert args[0] == mod.INSTALL_BIN
    assert args[1:5] == ["-o", "root", "-g", str(os.lstat(installed).st_gid)]
    assert args[5] == "-m"
    assert args[6] == "755"
    assert args[-1] == str(installed)
    assert args[-2] != str(installed)  # the source is the copy, never the target


def test_process_row_failed_when_digest_mismatch_after_install(mod, tmp_path, fake_root, repo):
    bare, work, c1 = repo
    clone = _clone(tmp_path, bare, "clone")
    installed = _make_installed(fake_root, "review-x", "stale")
    allow = {str(installed)}
    row = {"rel": "config/installed-copies.conf", "installed": str(installed)}
    word = mod.process_row(row, str(clone), c1, allow=allow, require_uid=UID,
                           run_install=lambda a: True, tmp_parent=str(tmp_path))
    assert word == "failed"
    # the installed file was never actually touched by the fake install
    assert installed.read_text() == "stale"


def test_process_row_install_call_fails(mod, tmp_path, fake_root, repo):
    bare, work, c1 = repo
    clone = _clone(tmp_path, bare, "clone")
    installed = _make_installed(fake_root, "review-x", "stale")
    allow = {str(installed)}
    row = {"rel": "config/installed-copies.conf", "installed": str(installed)}
    word = mod.process_row(row, str(clone), c1, allow=allow, require_uid=UID,
                           run_install=lambda a: False, tmp_parent=str(tmp_path))
    assert word == "failed"


# --------------------------------------------------------------------------
# D1 run -- end to end

def _root_config(tmp_path, manifest_clone, pins, allow):
    lines = [f"manifest {manifest_clone}"]
    for pin, clone in pins.items():
        lines.append(f"pin {pin} {clone}")
    for a in allow:
        lines.append(f"allow {a}")
    p = tmp_path / "root-install.conf"
    p.write_text("\n".join(lines) + "\n")
    return p


def _bypass_ownership(monkeypatch, mod):
    monkeypatch.setattr(mod, "_owned_and_locked_down", lambda path, require_uid: True)


def test_do_run_installs_a_behind_row_and_records_state(mod, tmp_path, repo_with_root, monkeypatch):
    bare, work, c1, installed = repo_with_root
    manifest_clone = _clone(tmp_path, bare, "manifest-clone")
    pin = _detached_pin(tmp_path, bare, "pin", c1)
    installed.parent.mkdir(parents=True, exist_ok=True)
    installed.write_text("stale")
    conf = _root_config(tmp_path, manifest_clone, {str(pin): str(manifest_clone)}, {str(installed)})
    _bypass_ownership(monkeypatch, mod)

    def fake_install(args):
        blob = (work / "reviewer-uid" / "review-x").read_text()
        Path(args[-1]).write_text(blob)
        return True

    monkeypatch.setattr(mod, "fetch_clone", lambda *a, **k: True)
    code = mod.do_run(
        config_path=str(conf), state_path=str(tmp_path / "state.json"),
        result_path=str(tmp_path / "result.json"), lock_path=str(tmp_path / "lock"),
        require_uid=UID, run_install=fake_install, tmp_parent=str(tmp_path))
    assert code == 0
    state = json.loads((tmp_path / "state.json").read_text())
    assert state["pins"][str(pin)] == c1
    result = json.loads((tmp_path / "result.json").read_text())
    assert result["pins"][str(pin)]["rows"][str(installed)] == "installed"
    assert installed.read_text() == (work / "reviewer-uid" / "review-x").read_text()
    assert oct(stat.S_IMODE(os.stat(tmp_path / "state.json").st_mode)) == oct(0o600)
    assert oct(stat.S_IMODE(os.stat(tmp_path / "result.json").st_mode)) == oct(0o644)


def test_do_run_second_run_reports_current(mod, tmp_path, repo_with_root, monkeypatch):
    bare, work, c1, installed = repo_with_root
    manifest_clone = _clone(tmp_path, bare, "manifest-clone")
    pin = _detached_pin(tmp_path, bare, "pin", c1)
    blob = (work / "reviewer-uid" / "review-x").read_text()
    installed.parent.mkdir(parents=True, exist_ok=True)
    installed.write_text(blob)
    conf = _root_config(tmp_path, manifest_clone, {str(pin): str(manifest_clone)}, {str(installed)})
    _bypass_ownership(monkeypatch, mod)
    monkeypatch.setattr(mod, "fetch_clone", lambda *a, **k: True)
    calls = []
    code = mod.do_run(
        config_path=str(conf), state_path=str(tmp_path / "state.json"),
        result_path=str(tmp_path / "result.json"), lock_path=str(tmp_path / "lock"),
        require_uid=UID, run_install=lambda a: calls.append(a) or True,
        tmp_parent=str(tmp_path))
    assert code == 0
    assert calls == []
    result = json.loads((tmp_path / "result.json").read_text())
    assert result["pins"][str(pin)]["rows"][str(installed)] == "current"


def test_do_run_wrong_uid_refuses_and_reads_nothing(mod, tmp_path, monkeypatch):
    read_attempts = []
    orig = Path.read_text

    def spy(self, *a, **k):
        read_attempts.append(str(self))
        return orig(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", spy)
    code = mod.do_run(config_path=str(tmp_path / "nope.conf"),
                      state_path=str(tmp_path / "s.json"),
                      result_path=str(tmp_path / "r.json"),
                      lock_path=str(tmp_path / "lock"),
                      require_uid=UID + 999)
    assert code == 2
    assert read_attempts == []


def test_do_run_malformed_config_exits_2_with_line_number(mod, tmp_path, capsys):
    conf = tmp_path / "root-install.conf"
    conf.write_text("manifest /a\nnonsense\n")
    code = mod.do_run(config_path=str(conf), state_path=str(tmp_path / "s.json"),
                      result_path=str(tmp_path / "r.json"), lock_path=str(tmp_path / "lock"),
                      require_uid=UID)
    assert code == 2
    assert "root-install.conf:2" in capsys.readouterr().err


def test_do_run_manifest_refused_exits_2(mod, tmp_path, repo, monkeypatch):
    bare, work, c1 = repo
    manifest_clone = _clone(tmp_path, bare, "manifest-clone")
    _commit(work, {"config/installed-copies.conf": "bad row here\n"})
    _push(work)
    _git(manifest_clone, "fetch", "origin")
    conf = _root_config(tmp_path, manifest_clone, {}, set())
    _bypass_ownership(monkeypatch, mod)
    monkeypatch.setattr(mod, "fetch_clone", lambda *a, **k: True)
    code = mod.do_run(config_path=str(conf), state_path=str(tmp_path / "s.json"),
                      result_path=str(tmp_path / "r.json"), lock_path=str(tmp_path / "lock"),
                      require_uid=UID)
    assert code == 2


def test_do_run_lock_held_exits_0_and_does_nothing(mod, tmp_path, monkeypatch):
    import fcntl
    lock_path = tmp_path / "lock"
    fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)
    try:
        read_attempts = []
        orig = Path.read_text

        def spy(self, *a, **k):
            read_attempts.append(str(self))
            return orig(self, *a, **k)

        monkeypatch.setattr(Path, "read_text", spy)
        code = mod.do_run(config_path=str(tmp_path / "nope.conf"),
                          state_path=str(tmp_path / "s.json"),
                          result_path=str(tmp_path / "r.json"),
                          lock_path=str(lock_path), require_uid=UID)
        assert code == 0
        assert read_attempts == []
    finally:
        os.close(fd)


def test_do_run_failed_fetch_still_installs_and_says_so(mod, tmp_path, repo_with_root, monkeypatch):
    bare, work, c1, installed = repo_with_root
    manifest_clone = _clone(tmp_path, bare, "manifest-clone")
    pin = _detached_pin(tmp_path, bare, "pin", c1)
    installed.parent.mkdir(parents=True, exist_ok=True)
    installed.write_text("stale")
    conf = _root_config(tmp_path, manifest_clone, {str(pin): str(manifest_clone)}, {str(installed)})
    _bypass_ownership(monkeypatch, mod)
    monkeypatch.setattr(mod, "fetch_clone", lambda *a, **k: False)

    def fake_install(args):
        blob = (work / "reviewer-uid" / "review-x").read_text()
        Path(args[-1]).write_text(blob)
        return True

    code = mod.do_run(config_path=str(conf), state_path=str(tmp_path / "state.json"),
                      result_path=str(tmp_path / "result.json"), lock_path=str(tmp_path / "lock"),
                      require_uid=UID, run_install=fake_install, tmp_parent=str(tmp_path))
    assert code == 0
    result = json.loads((tmp_path / "result.json").read_text())
    assert result["pins"][str(pin)]["clone_fetch_failed"] is True
    assert result["pins"][str(pin)]["rows"][str(installed)] == "installed"


def test_do_run_failed_row_does_not_advance_state(mod, tmp_path, repo_with_root, monkeypatch):
    bare, work, c1, installed = repo_with_root
    manifest_clone = _clone(tmp_path, bare, "manifest-clone")
    pin = _detached_pin(tmp_path, bare, "pin", c1)
    installed.parent.mkdir(parents=True, exist_ok=True)
    installed.write_text("stale")
    conf = _root_config(tmp_path, manifest_clone, {str(pin): str(manifest_clone)}, {str(installed)})
    _bypass_ownership(monkeypatch, mod)
    monkeypatch.setattr(mod, "fetch_clone", lambda *a, **k: True)
    # the fake install call "succeeds" but never actually writes the file,
    # so the post-install digest check sees a mismatch -- `failed`.
    code = mod.do_run(config_path=str(conf), state_path=str(tmp_path / "state.json"),
                      result_path=str(tmp_path / "result.json"), lock_path=str(tmp_path / "lock"),
                      require_uid=UID, run_install=lambda a: True, tmp_parent=str(tmp_path))
    assert code == 1
    assert not (tmp_path / "state.json").exists() or \
        str(pin) not in json.loads((tmp_path / "state.json").read_text())["pins"]


def test_do_run_no_git_call_with_pin_as_directory_and_scrubbed_env(
        mod, tmp_path, repo_with_root, monkeypatch):
    bare, work, c1, installed = repo_with_root
    manifest_clone = _clone(tmp_path, bare, "manifest-clone")
    pin = _detached_pin(tmp_path, bare, "pin", c1)
    installed.parent.mkdir(parents=True, exist_ok=True)
    installed.write_text("stale")
    conf = _root_config(tmp_path, manifest_clone, {str(pin): str(manifest_clone)}, {str(installed)})
    _bypass_ownership(monkeypatch, mod)
    monkeypatch.setattr(mod, "fetch_clone", lambda *a, **k: True)

    recorded = []
    orig_run = subprocess.run

    def spy_run(cmd, *a, **k):
        recorded.append((cmd, k.get("env")))
        return orig_run(cmd, *a, **k)

    monkeypatch.setattr(subprocess, "run", spy_run)

    def fake_install(args):
        blob = (work / "reviewer-uid" / "review-x").read_text()
        Path(args[-1]).write_text(blob)
        return True

    mod.do_run(config_path=str(conf), state_path=str(tmp_path / "state.json"),
              result_path=str(tmp_path / "result.json"), lock_path=str(tmp_path / "lock"),
              require_uid=UID, run_install=fake_install, tmp_parent=str(tmp_path))

    git_calls = [(cmd, env) for cmd, env in recorded if cmd and cmd[0] == mod.GIT_BIN]
    assert git_calls, "expected at least one git call"
    for cmd, env in git_calls:
        assert str(pin) not in cmd
        assert env is not None
        assert env.get("GIT_CONFIG_GLOBAL") == "/dev/null"
        assert env.get("GIT_CONFIG_SYSTEM") == "/dev/null"
        assert env.get("GIT_TERMINAL_PROMPT") == "0"


def test_do_run_explicit_refspec_overrides_clones_own_fetch_config(mod, tmp_path, repo):
    bare, work, c1 = repo
    clone = _clone(tmp_path, bare, "clone")
    _git(clone, "config", "remote.origin.fetch", "+refs/heads/nonsense:refs/remotes/origin/nonsense")
    c2 = _commit(work, {"x": "2"})
    _push(work)
    ok = mod.fetch_clone(str(clone), deploy_key="/nonexistent-key", known_hosts="/nonexistent-hosts")
    assert ok is True
    assert _git(clone, "rev-parse", "refs/remotes/origin/main").strip() == c2


def test_no_result_output_contains_a_digest(mod, tmp_path, repo_with_root, monkeypatch):
    bare, work, c1, installed = repo_with_root
    manifest_clone = _clone(tmp_path, bare, "manifest-clone")
    pin = _detached_pin(tmp_path, bare, "pin", c1)
    blob = (work / "reviewer-uid" / "review-x").read_text()
    digest = __import__("hashlib").sha256(blob.encode()).hexdigest()
    installed.parent.mkdir(parents=True, exist_ok=True)
    installed.write_text(blob)
    conf = _root_config(tmp_path, manifest_clone, {str(pin): str(manifest_clone)}, {str(installed)})
    _bypass_ownership(monkeypatch, mod)
    monkeypatch.setattr(mod, "fetch_clone", lambda *a, **k: True)
    mod.do_run(config_path=str(conf), state_path=str(tmp_path / "state.json"),
              result_path=str(tmp_path / "result.json"), lock_path=str(tmp_path / "lock"),
              require_uid=UID, run_install=lambda a: True, tmp_parent=str(tmp_path))
    text = (tmp_path / "result.json").read_text()
    assert digest not in text


# --------------------------------------------------------------------------
# `status`

def test_status_with_no_result_file(mod, tmp_path, capsys):
    code = mod.do_status(result_path=str(tmp_path / "nope.json"))
    assert code == 1
    assert "no result" in capsys.readouterr().out


def test_status_prints_the_result_file(mod, tmp_path, capsys):
    result_path = tmp_path / "result.json"
    mod.save_result(str(result_path),
                    {"at": 1.0, "pins": {"/p": {"commit": "a" * 40, "rows": {"/i": "current"}}}})
    code = mod.do_status(result_path=str(result_path))
    assert code == 0
    out = capsys.readouterr().out
    assert "/p" in out and "current" in out


# --------------------------------------------------------------------------
# CLI wiring

def test_main_run_requires_a_verb(mod):
    with pytest.raises(SystemExit):
        mod.main([])


def test_main_status_dispatches(mod, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(mod, "RESULT_PATH", str(tmp_path / "nope.json"))
    code = mod.main(["status"])
    assert code == 1


# --------------------------------------------------------------------------
# the launchd unit

def test_plist_shape():
    import plistlib
    path = Path(__file__).resolve().parent.parent / "launchd" / "org.eunomia.fleet-root-install.plist"
    data = plistlib.loads(path.read_bytes())
    assert data["ProgramArguments"][-2:] == [
        "/usr/local/libexec/fleet/sbin/fleet-root-install", "run"]
    assert data["WatchPaths"] == ["/Users/operator/dev/.fleet/pin-advanced"]
    assert "EnvironmentVariables" not in data


@pytest.mark.skipif(not Path("/usr/bin/plutil").exists(), reason="plutil not available")
def test_plist_lints_clean():
    path = Path(__file__).resolve().parent.parent / "launchd" / "org.eunomia.fleet-root-install.plist"
    r = subprocess.run(["/usr/bin/plutil", "-lint", str(path)], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout

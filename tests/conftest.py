"""Suite-wide guards against a test leaking process-global state.

There are two: `urllib.request.urlopen`, and `os.environ`. Each cost a full CI
lane before anyone saw it, and both failed the same way — see BOTH LOOK LIKE A
FLAKE at the bottom.

WHAT HAPPENED (2026-09-10, eunomia#252). Three angelia tests patched the sender
with a bare assignment:

    mod.urllib.request.urlopen = lambda *a, **k: R()

`mod.urllib` is not a per-module copy — it is the process-wide `urllib` module —
so that assignment replaced `urlopen` for every test that ran afterwards and was
never restored. All nineteen `_stub_server` tests in `tests/test_fleetforge.py`
then received the angelia body instead of the forge's:

    assert (200, {'failed': 0, 'pruned': 1, 'sent': 0}) == (200, {'id': 1})

It surfaced in exactly one of the two lanes that ran the same suite on the same
commit, because `pytest-randomly` gave them different seeds and only one ordering
put the angelia file first. `CI / tests` was green and `Plans / lint` was red,
which reads like a lint problem and is not one.

THE SAME THING AGAIN, IN THE ENVIRONMENT (2026-09-22, eunomia#522/#533).
`tests/test_verdict_sources.py` `_load()` assigns `os.environ[k] = v` and clears
those keys only on its NEXT call, so the last `_load` in the file leaves its
value in the process. One of them sets a deliberately invalid
`FLEET_VERDICT_SOURCE='cloud'`, and `verdict_source()` reads that variable live
and calls `sys.exit` on a value it does not recognise. Eleven tests in
`tests/test_repo.py` — which never mentions the variable — then died with

    SystemExit: fleet-watch: FLEET_VERDICT_SOURCE='cloud' is not 'broker' or 'direct'

on two unrelated branches at once, while `main` stayed green.

Reset-on-entry is why this survived so long. Several files keep a tuple of
variables to `pop` before each load (`_WATCH_ENV` in tests/test_fleet_watch.py
has eighteen, several added after a different escape, and the comments record
them). That protects the file
that owns the tuple and does nothing for the file that runs after it, so every
one of those comments is about a variable someone else's test set. Restoring on
the way OUT is the half nobody was doing.

WHY THIS ONE ONLY REPAIRS. The urlopen guard fails the culprit; this one does
not, yet. 18 of the 58 test files assign `os.environ[...]` directly, across 74
sites, and none of those assignments is wrong on its own — a failing guard would
turn them all red in one commit for a refactor that is not this fix. The restore
alone closes the hole: no test can inherit another's environment whether or not
the assignment is tidy. Tightening it to fail, once the call sites use
`monkeypatch.setenv`, is a follow-up and not a prerequisite.

BOTH LOOK LIKE A FLAKE, AND THAT IS THE EXPENSIVE PART. Neither leak fails the
test that causes it, and whether it fires at all is down to the order
`pytest-randomly` picks. So the same commit goes green in one lane and red in
the other, the failure names innocent tests in a file that has nothing to do
with the change under review, and the obvious readings — a bad runner, an
infrastructure flake, a lint problem — are all wrong. #522 was diagnosed as an
intermittent cihost runner, on the strength of a local suite that passed under
one pytest-randomly seed, before anyone read the job log.

WHY A GUARD AND NOT JUST THE FIX. The three call sites are fixed, but the shape
recurs: `mod.<stdlib module>.<attr> = x` looks local and is not. The failure it
produces names nineteen innocent tests in another file and never names the
culprit, so the cost of finding it again is what this file removes.

The guard REPAIRS before it fails. Leaving the leak in place would let one bad
test cascade into every later one, and the cascade is what buries the cause.

A RUN THAT NEVER ENDS (2026-09-27, eunomia#605). Two review runs of this suite
on opshost were still going after 2 days 21 hours, looping in
tests/test_watch_self_restart.py. Three things here made that possible, and
opshost ended at load average 368:

  - No test had a time limit. `_test_timeout` below fails any test that runs
    longer than EUNOMIA_TEST_TIMEOUT seconds (default 300).
  - Every `git commit` in a temp repo could start `git maintenance run --auto
    --detach`, which reparents to launchd and outlives the test and pytest.
    One commit every few seconds stacked up ~360 of them. The environment set
    at import below turns auto-maintenance off for every git this suite runs.
  - `fleet-watch resident()` installs a SIGTERM handler that only sets a flag,
    and nothing put the old one back. From then on `kill` did nothing to the
    pytest process; only `kill -9` stopped it. `_no_signal_leaks` restores the
    handlers after every test. Like the environment guard, it repairs and does
    not fail: installing that handler is resident()'s job.
"""
import importlib.machinery
import os
import signal
import sys
import tempfile
import urllib.request

import pytest


def _disable_git_auto_maintenance():
    """Append to GIT_CONFIG_COUNT rather than overwrite it, so a runner that
    already passes config through the environment keeps it."""
    n = int(os.environ.get("GIT_CONFIG_COUNT", "0") or 0)
    for key, value in (("maintenance.auto", "false"), ("gc.auto", "0")):
        os.environ[f"GIT_CONFIG_KEY_{n}"] = key
        os.environ[f"GIT_CONFIG_VALUE_{n}"] = value
        n += 1
    os.environ["GIT_CONFIG_COUNT"] = str(n)


_disable_git_auto_maintenance()

# Add a (module, attribute) pair here when a test is caught leaking one.
_GLOBALS = (
    (urllib.request, "urlopen"),
)


@pytest.fixture(autouse=True)
def _no_process_global_leaks():
    """Fail the test that leaks, not the twenty that follow it.

    Also catches a test that leaves the working directory changed (plan
    0245 D3): a test that `os.chdir`s and does not return would otherwise
    leave every later test on its worker running somewhere that is not the
    repository, which reads exactly like the "database in the wrong place"
    symptom this plan exists to make replayable. `_config_stand_ins` sets
    this fixture up before `monkeypatch`, so a plain `monkeypatch.chdir` has
    already been undone by the time the check below runs."""
    before = [(mod, attr, getattr(mod, attr)) for mod, attr in _GLOBALS]
    before_cwd = os.getcwd()
    yield
    leaked = []
    for mod, attr, original in before:
        if getattr(mod, attr) is not original:
            setattr(mod, attr, original)      # repair FIRST — see the docstring
            leaked.append(f"{mod.__name__}.{attr}")

    try:
        after_cwd = os.getcwd()
    except OSError:
        after_cwd = None
    cwd_message = None
    if after_cwd != before_cwd:
        os.chdir(before_cwd)                  # repair FIRST, same as above
        where_now = repr(after_cwd) if after_cwd is not None else \
            "a directory that no longer exists"
        cwd_message = (
            f"this test left the working directory changed: was {before_cwd!r}, "
            f"now {where_now}. It has been changed back to {before_cwd!r} so the "
            "rest of the run is not collateral. A test that changes directories "
            "should use `monkeypatch.chdir(...)`, which restores it automatically."
        )

    messages = []
    if leaked:
        messages.append(
            "this test left process-global state patched: " + ", ".join(leaked) +
            ". `mod.urllib.request.urlopen = x` patches the SHARED module, not a "
            "copy — use `monkeypatch.setattr(mod.urllib.request, 'urlopen', x)`, "
            "which restores. It has been repaired so the rest of the run is not "
            "collateral."
        )
    if cwd_message:
        messages.append(cwd_message)
    if messages:
        pytest.fail(" ".join(messages))


@pytest.fixture(autouse=True)
def _no_env_leaks():
    """Restore `os.environ` after every test.

    `os.environ` is process-global exactly like the module attributes above, and
    it leaks the same way: `os.environ["X"] = v` outlives the test that wrote it
    and is read by whatever runs next. See the module docstring for the run that
    paid for this.

    Only the keys a test actually changed are touched, so the repair is a no-op
    for the tests that use `monkeypatch.setenv` and already clean up after
    themselves.
    """
    before = dict(os.environ)
    yield
    for key in [k for k in os.environ if k not in before]:
        del os.environ[key]                       # added by the test
    for key, value in before.items():
        if os.environ.get(key) != value:
            os.environ[key] = value               # changed or deleted by it


@pytest.fixture(autouse=True)
def _no_reviewer_roots(tmp_path_factory, monkeypatch):
    """Point plan 0092's reviewer-published paths at nothing, so no test reads (or
    pages on) the real /Users/Shared/dispatch-review of the host running the suite.
    A test that wants a root sets the variable itself."""
    nowhere = tmp_path_factory.mktemp("no-reviewer")
    monkeypatch.setenv("FLEET_REVIEWER_TRANSCRIPTS", str(nowhere / "transcripts"))
    monkeypatch.setenv("FLEET_REVIEWER_GUARD_LOG", str(nowhere / "secret-guard.log"))


@pytest.fixture(autouse=True)
def _no_owner_channel_plist(monkeypatch):
    """Keep `bin/ownerchannel.py` off the real installed watcher plist (plan
    0265). A suite run with `pytest -s` at a terminal on opshost has a real
    terminal on stdin and a real plist in the default place, and
    `_require_owner`'s callers would read it. A test of `adopt()` itself
    points the variable at a plist it writes in `tmp_path`."""
    monkeypatch.setenv("FLEET_OWNER_CHANNEL_PLIST", "/nonexistent/fleet-watch.plist")


@pytest.fixture(autouse=True)
def _no_host_review_path():
    """Keep fleet-watch's review-path probe (plan 0095) off the host's real
    talos contract and eunomia pin. On opshost both exist, and a test that spawns
    would be held by whatever state the live pin is in. A test of the probe sets
    these itself."""
    os.environ["FLEET_REVIEW_CONTRACT"] = "/nonexistent/eunomia-calls.json"
    os.environ["FLEET_REVIEW_PINS"] = "/nonexistent/pins/bin"


# What the suite-wide token helper prints on stderr before it fails.
NO_TOKEN_HELPER = "a test must set FLEET_CLAUDE_TOKEN_CMD to a stub of its own"


@pytest.fixture(autouse=True)
def _no_host_claude_token(monkeypatch):
    """Keep every test off the operator's real Claude token helper.

    `orchestrator.claude_token()` runs `FLEET_CLAUDE_TOKEN_CMD`, and with the
    variable unset it runs `~/bin/fetch-claude-oauth-token.sh`. On opshost that
    helper exists and works, so a test that reaches a spawn without stubbing
    it fetches the operator's real token and hands it to whatever the test
    spawns. CI has no such helper, so the same test fails there and passes
    here, quietly. Measured 2026-11-13: tests/test_fleet_triage.py fetched the
    real token about 130 times in one local run, the first time its spawn path
    asked for one. Nothing stored it, because that file's fake records the
    names of its environment variables and never their values.

    So the default for every test is a helper that fails and says why. A test
    that needs a token sets a stub itself, and one that forgets fails on every
    host instead of working on the one host that has a credential."""
    monkeypatch.setenv("FLEET_CLAUDE_TOKEN_CMD", f"echo '{NO_TOKEN_HELPER}' >&2; exit 1")


NO_AUTHOR_TOKEN_HELPER = "a test must set FLEET_AUTHOR_TOKEN_CMD to a stub of its own"
AUTHOR_TOKEN_MARKER = os.path.join(tempfile.gettempdir(),
                                   f"eunomia-author-token-called-{os.getpid()}")
NO_AUTHOR_TOKEN_CMD = (f"echo '{NO_AUTHOR_TOKEN_HELPER}' >&2; "
                       f"touch '{AUTHOR_TOKEN_MARKER}'; exit 1")


@pytest.fixture(autouse=True)
def _no_host_author_token(monkeypatch):
    """Plan 0277 D1: keep every test off the authoring token helper, as
    `_no_host_claude_token` does for the Claude one. `token_for("authoring")`
    falls back to `~/bin/fetch-forgejo-token.sh`, which on the operator's host
    mints the real token. The default is a helper that fails loudly and leaves
    a marker; a test that needs a token stubs it itself."""
    monkeypatch.setenv("FLEET_AUTHOR_TOKEN_CMD", NO_AUTHOR_TOKEN_CMD)


@pytest.fixture(autouse=True)
def _config_stand_ins(_no_process_global_leaks, _no_env_leaks, tmp_path_factory,
                      monkeypatch):
    """Plan 0132: the orchestrator reads the configured reviewers and the review
    bar from `fleet-models` / `fleet-config`, and a test fleet database lists none
    (`fleet-models reviewers` exits 3). Point it at one reviewer and bar `high`;
    a test of the config reads sets its own.

    It names `_no_process_global_leaks` first so that fixture is set up before
    `monkeypatch` and torn down after it; otherwise an autouse fixture sorting
    ahead of the guard pulls `monkeypatch` in first, the guard checks before
    monkeypatch undoes, and every test that patches urlopen reads as a leak.

    `_no_env_leaks` is named before `monkeypatch` for the same reason, and its
    failure is worse: a silent leak, not a false alarm. Autouse fixtures sort by
    name, so this one pulled `monkeypatch` in ahead of the environment guard,
    which then restored `os.environ` BEFORE monkeypatch undid. A test that
    assigns `os.environ["X"] = a` and then calls `monkeypatch.setenv("X", b)`
    (tests/test_orchestrator_ci.py: `_load(..., FLEET_DB=a)` then
    `setenv("FLEET_DB", db)`) had the guard delete X, then monkeypatch put back
    `a`, its idea of the value before. That `FLEET_DB` outlived the test, and on
    CI worker gw6 (eunomia#1666, #1668, 2026-11-20) tests/test_flash_tester.py
    then wrote its lane_run row into another test's database and found none in
    its own."""
    d = tmp_path_factory.mktemp("cfgbin")
    (d / "fleet-models").write_text(
        '#!/bin/sh\necho \'[{"ordinal": 1, "runner": "r", "model": "m"}]\'\n')
    (d / "fleet-config").write_text(
        '#!/bin/sh\necho \'{"key": "review_bar", "value": "high"}\'\n')
    for f in d.iterdir():
        f.chmod(0o755)
    monkeypatch.setenv("FLEET_CONFIG_BIN", str(d))


@pytest.fixture(autouse=True)
def _watch_repos_conf_stand_in(tmp_path_factory):
    """Plan 0134: keep fleet-watch off the real config/repos.conf; see
    tests/fakes/repos_conf_shim.py. FLEET_WATCH_REPOS is read by the harness,
    not by fleet-watch."""
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "fakes"))
    try:
        import repos_conf_shim
    except ImportError:         # a copy of this file in a scratch dir (test_env_isolation)
        yield
        return
    finally:
        sys.path.pop(0)
    original = repos_conf_shim.install(tmp_path_factory.mktemp("repos-conf"))
    try:
        yield
    finally:
        importlib.machinery.SourceFileLoader.exec_module = original


_SIGNALS = tuple(getattr(signal, name) for name in ("SIGTERM", "SIGINT", "SIGHUP")
                 if hasattr(signal, name))


@pytest.fixture(autouse=True)
def _no_signal_leaks():
    """Put back any signal handler a test replaced. See A RUN THAT NEVER ENDS
    above: a leaked handler is how `kill` stopped working on a runaway run."""
    before = {sig: signal.getsignal(sig) for sig in _SIGNALS}
    yield
    for sig, handler in before.items():
        if signal.getsignal(sig) is not handler:
            signal.signal(sig, handler)


@pytest.fixture(autouse=True)
def _test_timeout(request):
    """Fail a test that runs longer than EUNOMIA_TEST_TIMEOUT seconds (default
    300; 0 turns it off). SIGALRM, not pytest-timeout: the suite runs under
    whatever python the host has (CI's venv, a review's Xcode 3.9), and this
    needs nothing installed. `pytest.fail` raises a BaseException, so it gets
    past `except Exception` handlers inside the code under test."""
    seconds = int(os.environ.get("EUNOMIA_TEST_TIMEOUT", "300") or 0)
    if seconds <= 0 or not hasattr(signal, "SIGALRM"):
        yield
        return

    def _expired(_signum, _frame):
        pytest.fail(f"{request.node.nodeid} ran longer than {seconds}s "
                    "(EUNOMIA_TEST_TIMEOUT)", pytrace=True)

    previous = signal.signal(signal.SIGALRM, _expired)
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


# Plan 0245: make a red run replayable. These two hooks run in the pytest
# CONTROLLER only — with xdist, a worker's own reports reach this process's
# `pytest_runtest_logreport` via `DSession.worker_testreport`, which is also
# where `report.node` (and so the worker id) gets set; without xdist there is
# no `report.node` and the worker is "main". `pytest_terminal_summary` fires
# once, in the controller, never in a worker (xdist's own summary hook is the
# proof: it reads the same `terminalreporter` plugin, which workers do not
# register). See docs/ci.md, "When a test run is red".
_WORKER_ORDER: dict = {}
_WORKER_FAILED: dict = {}


def _workerid(report):
    node = getattr(report, "node", None)
    return node.workerinput["workerid"] if node is not None else "main"


def pytest_runtest_logreport(report):
    worker = _workerid(report)
    order = _WORKER_ORDER.setdefault(worker, [])
    if report.when == "setup":
        order.append(report.nodeid)
    if report.failed:
        # A worker that crashed before sending a setup report
        # (xdist's `handle_crashitem`) never appended this node id above.
        if not order or order[-1] != report.nodeid:
            order.append(report.nodeid)
        _WORKER_FAILED.setdefault(worker, set()).add(report.nodeid)


def pytest_terminal_summary(terminalreporter, config):
    if config.pluginmanager.hasplugin("randomly"):
        terminalreporter.write_line(
            f"RANDOMLY_SEED={config.getoption('randomly_seed')}")
    for worker, failed in _WORKER_FAILED.items():
        if not failed:
            continue
        order = _WORKER_ORDER[worker]
        last = max(i for i, nodeid in enumerate(order) if nodeid in failed)
        terminalreporter.write_line(f"ORDER {worker}")
        for nodeid in order[:last + 1]:
            terminalreporter.write_line(("FAILED " if nodeid in failed else "") + nodeid)


@pytest.fixture(autouse=True)
def _no_host_angelia(monkeypatch):
    """Keep every test off the host's real angelia (plan 0301). `bin/fleet-merge`
    runs `bin/fleet-alarm` as a child when its critical-path read fails, and the
    child inherits this process's environment: with the unit's `FLEET_ANGELIA_*`
    in the operator's shell, a test of an unreadable policy would run the real
    token helper and push a false fleet-wide hold page. A test that wants a
    channel points these at a double of its own."""
    for key in ("FLEET_ANGELIA_URL", "FLEET_ANGELIA_APP", "FLEET_ANGELIA_TOKEN_CMD"):
        monkeypatch.delenv(key, raising=False)

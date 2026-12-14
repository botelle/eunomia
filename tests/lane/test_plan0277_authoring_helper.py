"""Plan 0277 D1, observed from outside the code: the orchestrator test files
never reach an authoring-token helper that the test run itself did not stub.

Two canaries stand in for the host's helpers. FLEET_AUTHOR_TOKEN_CMD names
one. HOME is a scratch directory whose bin/fetch-forgejo-token.sh is the
other. Each prints on stderr, appends to its own marker file and exits 1, so
nothing real is ever minted. The suite's own conftest fixture is expected to
replace the first for every test, and nothing may fall back to the second.
"""

import os
import site
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# The four files the plan measured reaching the helper, and the new one.
SUITE_FILES = (
    "tests/test_orchestrator.py",
    "tests/test_orchestrator_session.py",
    "tests/test_orchestrator_plan_hints.py",
    "tests/test_writer_said.py",
    "tests/test_orchestrator_lease_settle.py",
)
SUITE_TIMEOUT = 3600


def _canary(script, marker, label):
    script.write_text(
        "#!/bin/sh\n"
        f"echo '{label}: plan 0277 lane canary reached' >&2\n"
        f"echo reached >> '{marker}'\n"
        "exit 1\n"
    )
    script.chmod(0o755)


def _scrubbed_env(home):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("FLEET_", "EUNOMIA_"))}
    env["HOME"] = str(home)
    # HOME moves, so keep this interpreter's user site (where pytest may live)
    # reachable; otherwise the inner run dies before collecting anything.
    env.setdefault("PYTHONUSERBASE", site.getuserbase())
    env["GIT_AUTHOR_NAME"] = env["GIT_COMMITTER_NAME"] = "lane-test"
    env["GIT_AUTHOR_EMAIL"] = env["GIT_COMMITTER_EMAIL"] = "lane-test@example.invalid"
    return env


def _tail(text, lines=40):
    return "\n".join(text.splitlines()[-lines:])


@pytest.fixture(scope="module")
def suite_run(tmp_path_factory):
    base = tmp_path_factory.mktemp("plan0277-d1")
    home = base / "home"
    (home / "bin").mkdir(parents=True)
    env_marker = base / "env-helper.marker"
    default_marker = base / "default-helper.marker"
    env_cmd = base / "author-token-canary.sh"
    _canary(env_cmd, env_marker, "FLEET_AUTHOR_TOKEN_CMD")
    _canary(home / "bin" / "fetch-forgejo-token.sh", default_marker,
            "fetch-forgejo-token.sh")
    env = _scrubbed_env(home)
    env["FLEET_AUTHOR_TOKEN_CMD"] = str(env_cmd)
    env["EUNOMIA_FLEET_DIR"] = str(base / "fleet")
    env["FLEET_WORK_ROOT"] = str(base / "work")
    env["FLEET_DB"] = str(base / "scratch-fleet.db")
    files = [f for f in SUITE_FILES if (ROOT / f).is_file()]
    if not files:
        pytest.fail("none of the orchestrator test files exist")
    started = time.monotonic()
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *files],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=SUITE_TIMEOUT,
    )
    return {
        "proc": proc,
        "files": files,
        "seconds": time.monotonic() - started,
        "markers": {"FLEET_AUTHOR_TOKEN_CMD": env_marker,
                    "~/bin/fetch-forgejo-token.sh": default_marker},
    }


@pytest.mark.covers("D1")
def test_no_orchestrator_test_reaches_an_unstubbed_authoring_helper(suite_run):
    out = suite_run["proc"].stdout + suite_run["proc"].stderr
    assert " passed" in out, (
        "the orchestrator suite never ran, so no helper could have been reached\n"
        + _tail(out))
    reached = {
        name: len(path.read_text().splitlines())
        for name, path in suite_run["markers"].items() if path.exists()
    }
    assert not reached, (
        f"authoring helper reached {reached} while running {suite_run['files']}\n"
        + _tail(suite_run["proc"].stdout + suite_run["proc"].stderr)
    )


@pytest.mark.covers("D1")
def test_orchestrator_tests_pass_with_every_authoring_helper_failing(suite_run):
    proc = suite_run["proc"]
    assert proc.returncode == 0, (
        f"exit {proc.returncode} after {suite_run['seconds']:.0f}s\n"
        + _tail(proc.stdout + proc.stderr)
    )

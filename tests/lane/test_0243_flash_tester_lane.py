"""Plan 0243, D1: fleet-lane accepts sub-antigravity-flash at gate 3.

Blackbox: drives bin/fleet-lane --dry-run in an isolated fleet area and reads
only its exit code and output. A runner the plan names as having no lane
adapter (sub-sonnet) is the control: if it does not draw the gate-3 refusal
here, this environment cannot reach gate 3, and the tests that depend on it
skip rather than pass on a refusal from an earlier gate.
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
BIN = ROOT / "bin"
REPO = "operator/eunomia"
PLAN = "0243-gemini-flash-can-be-the-tester"
FLASH = "sub-antigravity-flash"
ANTIGRAVITY = "sub-antigravity"
NO_ADAPTER = "sub-sonnet"
GATE3 = "has no entry in this program's adapter table"
KEEP_ENV = ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "USER", "LOGNAME", "TZ")


def _output(proc):
    text = (proc.stdout or "") + (proc.stderr or "")
    return text.replace("\u2019", "'")


def _run(program, args, env):
    return subprocess.run(
        [sys.executable, str(BIN / program), *args],
        cwd=ROOT,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=300,
    )


@pytest.fixture(scope="module")
def lane(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("lane0243")
    home = tmp / "home"
    home.mkdir()
    env = {k: os.environ[k] for k in KEEP_ENV if k in os.environ}
    env.update(
        HOME=str(home),
        FLEET_DB=str(tmp / "fleet.db"),
        EUNOMIA_FLEET_DIR=str(tmp / "fleet"),
        FLEET_WORK_ROOT=str(tmp / "work"),
        FLEET_NTFY_URL="http://127.0.0.1:9/lane-0243",
    )
    head = subprocess.run(
        ["git", "-C", str(ROOT), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
    )
    if head.returncode != 0:
        pytest.skip("no git commit at the repository root to pass as --sha")
    sha = head.stdout.strip()

    migrate = _run("fleet-db-migrate", [], env)
    if migrate.returncode != 0:
        pytest.skip("fleet-db-migrate could not seed an isolated fleet.db: " + _output(migrate)[-400:])
    for ordinal, runner in enumerate((NO_ADAPTER, ANTIGRAVITY, FLASH), start=1):
        seat = _run("fleet-models", ["set", REPO, "tester", str(ordinal), runner], env)
        if seat.returncode != 0:
            pytest.skip(f"fleet-models would not seat {runner} at tester {ordinal}: " + _output(seat)[-400:])
    # Best effort: the cap gate comes after gate 3, so nothing below depends on it.
    _run("fleet-config", ["set", "lane_run_cap", f"{NO_ADAPTER}=1,{ANTIGRAVITY}=1,{FLASH}=1"], env)

    def run(runner):
        return _run("fleet-lane", [REPO, PLAN, "--sha", sha, "--runner", runner, "--dry-run"], env)

    return run


@pytest.fixture(scope="module")
def gate3_reached(lane):
    control = lane(NO_ADAPTER)
    if GATE3 not in _output(control):
        pytest.skip(
            f"control runner {NO_ADAPTER} did not draw the gate-3 refusal here "
            f"(exit {control.returncode}); an earlier gate stops every runner: "
            + _output(control)[-600:]
        )
    return control


@pytest.mark.covers()
def test_runner_without_adapter_is_refused_with_exit_1(gate3_reached):
    assert gate3_reached.returncode == 1, _output(gate3_reached)[-2000:]


@pytest.mark.covers("D1")
def test_flash_is_not_refused_at_gate3(lane, gate3_reached):
    proc = lane(FLASH)
    out = _output(proc)
    assert GATE3 not in out, out[-2000:]
    assert proc.returncode != 2, out[-2000:]


@pytest.mark.covers("D1")
def test_flash_dry_run_ends_as_antigravity_does(lane, gate3_reached):
    argon = lane(ANTIGRAVITY)
    flash = lane(FLASH)
    assert GATE3 not in _output(argon), _output(argon)[-2000:]
    assert flash.returncode == argon.returncode, (
        f"{ANTIGRAVITY} exit {argon.returncode}:\n{_output(argon)[-1500:]}\n"
        f"{FLASH} exit {flash.returncode}:\n{_output(flash)[-1500:]}"
    )


@pytest.mark.covers("D1")
def test_flash_dry_run_never_names_argon(lane, gate3_reached):
    out = _output(lane(FLASH))
    assert "argon" not in out.lower(), out[-2000:]

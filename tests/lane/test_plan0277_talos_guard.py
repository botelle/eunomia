"""Plan 0277 D2, observed by running the live talos contract module.

EUNOMIA_TALOS_CONTRACT is set and FLEET_DB is pointed at, or near, the
fleet's own tree. HOME and EUNOMIA_FLEET_DIR are scratch directories, so even
a module with no guard writes nothing real. The guard is seen by the module
failing, naming FLEET_DB, and by no database file appearing in either tree.
"""

import os
import re
import site
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
LIVE = "tests/test_talos_contract_live.py"
RUN_TIMEOUT = 900


def _scrubbed_env(home):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("FLEET_", "EUNOMIA_"))}
    env["HOME"] = str(home)
    # HOME moves, so keep this interpreter's user site (where pytest may live)
    # reachable; otherwise the inner run dies before collecting anything.
    env.setdefault("PYTHONUSERBASE", site.getuserbase())
    return env


def _layout(tmp_path, fleet_dir_name):
    home = tmp_path / "home"
    literal = home / "dev" / ".fleet"
    literal.mkdir(parents=True)
    fleet_dir = tmp_path / fleet_dir_name
    fleet_dir.mkdir(parents=True)
    (tmp_path / "outside").mkdir()
    return home, literal, fleet_dir


def _run(tmp_path, home, fleet_dir, fleet_db):
    if not (ROOT / LIVE).is_file():
        pytest.fail(f"{LIVE} does not exist")
    stub = tmp_path / "stub-talos-contract.json"
    stub.write_text("{}\n")
    env = _scrubbed_env(home)
    env["EUNOMIA_TALOS_CONTRACT"] = str(stub)
    env["EUNOMIA_FLEET_DIR"] = str(fleet_dir)
    env["FLEET_WORK_ROOT"] = str(tmp_path / "work")
    if fleet_db is not None:
        env["FLEET_DB"] = fleet_db
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", LIVE, "-q", "-p", "no:cacheprovider",
         "-rfEs", "--tb=short"],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=RUN_TIMEOUT,
    )
    return proc, proc.stdout + proc.stderr


def _db_files(*roots):
    return sorted(
        str(p) for root in roots for p in root.rglob("*")
        if p.is_file() and ".db" in p.name
    )


def _ran(out):
    """The inner pytest got as far as a summary line (it was not a dead start)."""
    return re.search(r"\b\d+ (passed|failed|skipped|errors?|deselected)\b", out)


def _tail(text, lines=40):
    return "\n".join(text.splitlines()[-lines:])


def _link(tmp_path, target):
    link = tmp_path / "outside" / "link"
    link.symlink_to(target, target_is_directory=True)
    return str(link / "talos.db")


# id -> (EUNOMIA_FLEET_DIR name under tmp_path, FLEET_DB builder)
REFUSED = {
    "unset": ("fleet", lambda t, lit, fd: None),
    "empty": ("fleet", lambda t, lit, fd: ""),
    "fleet-default": ("fleet", lambda t, lit, fd: str(fd / "fleet.db")),
    "under-fleet-dir": ("fleet", lambda t, lit, fd: str(fd / "nested" / "talos.db")),
    "dotdot-into-fleet-dir": (
        "fleet", lambda t, lit, fd: str(t / "outside" / ".." / "fleet" / "talos.db")),
    "symlink-into-fleet-dir": ("fleet", lambda t, lit, fd: _link(t, fd)),
    "literal-dev-fleet": ("elsewhere/fleet", lambda t, lit, fd: str(lit / "fleet.db")),
    "tilde-dev-fleet": ("elsewhere/fleet", lambda t, lit, fd: "~/dev/.fleet/talos.db"),
    "symlink-into-literal": ("elsewhere/fleet", lambda t, lit, fd: _link(t, lit)),
}


@pytest.mark.covers("D2")
@pytest.mark.parametrize("case", sorted(REFUSED))
def test_live_contract_module_refuses_a_live_fleet_db(tmp_path, case):
    fleet_dir_name, build = REFUSED[case]
    home, literal, fleet_dir = _layout(tmp_path, fleet_dir_name)
    fleet_db = build(tmp_path, literal, fleet_dir)
    proc, out = _run(tmp_path, home, fleet_dir, fleet_db)
    assert proc.returncode not in (0, 5), (
        f"FLEET_DB={fleet_db!r}: module exit {proc.returncode}, expected it to fail\n"
        + _tail(out))
    assert "FLEET_DB" in out, f"the failure does not name FLEET_DB\n{_tail(out)}"
    written = _db_files(fleet_dir, literal)
    assert not written, (
        f"FLEET_DB={fleet_db!r}: a database was written under the fleet tree: {written}")


@pytest.mark.covers("D2")
def test_live_contract_module_does_not_refuse_a_db_outside_the_fleet_tree(tmp_path):
    home, literal, fleet_dir = _layout(tmp_path, "fleet")
    runner_temp = tmp_path / "runner-temp"
    runner_temp.mkdir()
    proc, out = _run(tmp_path, home, fleet_dir,
                     str(runner_temp / "talos-contract-fleet.db"))
    assert _ran(out), f"the live contract module never ran\n{_tail(out)}"
    refusals = [line for line in out.splitlines()
                if line.startswith(("ERROR", "FAILED")) and "FLEET_DB" in line]
    assert not refusals, (
        "a FLEET_DB outside the fleet tree was refused:\n" + "\n".join(refusals))

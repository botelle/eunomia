# Plan 0263 D1, blackbox: a fleet-reviews report with no estimated cost
# carries no estimate mark. Only the negative half of DoD2 is reachable
# without seeding review rows and fleet-families change rows, whose
# schemas the contract does not declare (see the lane gaps).
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
REVIEWS = ROOT / 'bin' / 'fleet-reviews'
MIGRATE = ROOT / 'bin' / 'fleet-db-migrate'


def _env(tmp_path):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(('FLEET_', 'EUNOMIA_', 'FORGEJO_'))}
    for name in ('home', 'fleet', 'work'):
        (tmp_path / name).mkdir(exist_ok=True)
    env['FLEET_DB'] = str(tmp_path / 'fleet.db')
    env['EUNOMIA_FLEET_DIR'] = str(tmp_path / 'fleet')
    env['FLEET_WORK_ROOT'] = str(tmp_path / 'work')
    env['HOME'] = str(tmp_path / 'home')
    return env


def _run(prog, args, env):
    return subprocess.run([sys.executable, str(prog), *args], env=env,
                          stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, timeout=120)


@pytest.mark.covers('D1', 'DoD2')
def test_report_with_no_estimated_cost_has_no_mark(tmp_path):
    env = _env(tmp_path)
    _run(MIGRATE, [], env)
    assert Path(env['FLEET_DB']).exists(), 'fleet-db-migrate did not create FLEET_DB'
    done = _run(REVIEWS, ['--report'], env)
    assert done.returncode == 0, (done.stdout, done.stderr)
    assert '~' not in done.stdout
    assert 'estimated:' not in done.stdout


@pytest.mark.covers()
def test_report_without_database_still_exits_one(tmp_path):
    env = _env(tmp_path)
    done = _run(REVIEWS, ['--report'], env)
    assert done.returncode == 1, (done.stdout, done.stderr)

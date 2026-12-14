'''Plan 0229's definition of done: its own plan file lints clean.'''
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PLAN = ROOT / 'plans' / '0229-a-lane-that-met-lands-and-one-that-cannot-is-closed.md'


def test_plan_0229_lints_clean():
    if not PLAN.is_file():
        pytest.skip('plan file not present at %s' % PLAN)
    proc = subprocess.run([sys.executable, str(ROOT / 'bin' / 'fleet-plan'), 'lint', str(PLAN)],
                          cwd=str(ROOT), capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, (proc.stdout, proc.stderr)

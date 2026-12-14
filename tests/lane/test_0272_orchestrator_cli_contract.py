"""Plan 0272 declares spec_impact none: the orchestrator's CLI surface is unchanged.

Only the argument-count refusal is reachable without a forge: the declared
behaviour says a wrong number of positional arguments exits 2, warns to
stderr, and stdout is empty, always.
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
ORCHESTRATOR = ROOT / 'bin' / 'orchestrator'
PLAN_REL = 'plans/0272-only-the-owner-instructs-the-fleet.md'


def _env(tmp_path):
    fleet = tmp_path / 'fleet'
    fleet.mkdir()
    transcripts = tmp_path / 'transcripts'
    transcripts.mkdir()
    home = tmp_path / 'home'
    home.mkdir()
    # No FLEET_ANGELIA_* or FLEET_NTFY_URL: a page attempt cannot leave the box.
    return {
        'PATH': os.environ.get('PATH', '/usr/bin:/bin'),
        'HOME': str(home),
        'TMPDIR': str(tmp_path),
        'LANG': 'C.UTF-8',
        'EUNOMIA_FLEET_DIR': str(fleet),
        'EUNOMIA_TRANSCRIPT_DIR': str(transcripts),
        'FLEET_DB': str(tmp_path / 'absent-fleet.db'),
    }


@pytest.mark.parametrize('argv', [
    ['operator/eunomia', PLAN_REL],
    ['operator/eunomia', PLAN_REL, 'extra-one', 'extra-two'],
])
def test_wrong_positional_count_exits_2_with_no_stdout(tmp_path, argv):
    proc = subprocess.run(
        [sys.executable, str(ORCHESTRATOR), *argv],
        env=_env(tmp_path), cwd=tmp_path,
        capture_output=True, text=True, timeout=120,
    )
    assert proc.returncode == 2, proc.stderr
    assert proc.stdout == ''
    assert proc.stderr.strip(), 'a refusal warns to stderr'

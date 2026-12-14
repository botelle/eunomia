'''bin/fleet-triage argument surface and gate refusals.

The contract names the triager as `claude` found on PATH (TRIAGE_ARGV); a
stand-in on PATH records whether anything was spawned. The declared
behaviour says a refusal at a gate spawns nothing.
'''
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TRIAGE = ROOT / 'bin' / 'fleet-triage'


def _env(tmp_path):
    home = tmp_path / 'home'
    home.mkdir(exist_ok=True)
    fake_bin = tmp_path / 'fakebin'
    fake_bin.mkdir(exist_ok=True)
    marker = tmp_path / 'claude-spawned'
    claude = fake_bin / 'claude'
    claude.write_text('#!/bin/sh\necho spawned >> ' + str(marker) + '\necho not-json\n')
    claude.chmod(0o755)
    env = {
        'PATH': str(fake_bin) + os.pathsep + os.environ.get('PATH', '/usr/bin:/bin'),
        'HOME': str(home),
        'LANG': 'C.UTF-8',
        'TMPDIR': str(tmp_path),
        'FLEET_DB': str(tmp_path / 'fleet.db'),
        'EUNOMIA_FLEET_DIR': str(tmp_path / 'fleet'),
        'FLEET_WORK_ROOT': str(tmp_path / 'work'),
        'FLEET_FORGEJO_URL': 'http://127.0.0.1:9',
        'FLEET_CLAUDE_TOKEN_CMD': '/usr/bin/false',
    }
    return env, marker


def _run(tmp_path, *args):
    env, marker = _env(tmp_path)
    proc = subprocess.run([sys.executable, str(TRIAGE), *args], env=env,
                          cwd=str(tmp_path), capture_output=True, text=True,
                          timeout=120)
    return proc, marker


def test_missing_impl_sha_is_a_usage_error(tmp_path):
    proc, marker = _run(tmp_path, 'operator/eunomia', '9999-no-such-plan')
    assert proc.returncode == 2, proc.stderr
    assert not marker.exists()


def test_missing_findings_refuses_with_exit_1_and_spawns_nothing(tmp_path):
    proc, marker = _run(tmp_path, 'operator/eunomia', '9999-no-such-plan',
                        '--impl-sha', '0' * 40, '--dry-run', '--no-post')
    assert proc.returncode == 1, (proc.stdout, proc.stderr)
    assert not marker.exists(), 'a refusal at a gate must spawn no triager'

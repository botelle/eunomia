# Blackbox runs of bin/fleet-followups triage with a non-Claude runner selected
# through FLEET_FOLLOWUP_RUNNER, in an isolated fleet tree, with fake model and
# sudo binaries first on PATH and a recording stub forge. Only invariants that
# hold whichever way the contract's undeclared ordering falls are asserted.
import http.server
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
BIN = ROOT / 'bin' / 'fleet-followups'
MIGRATE = ROOT / 'bin' / 'fleet-db-migrate'
TOKEN = 'tok-0256-SENTINEL-c0ffee5eed'
FAKES = ('claude', 'codex', 'muse', 'antigravity', 'agy', 'gemini', 'sudo')
HARNESSES = ('codex', 'muse', 'antigravity')


class _Forge:
    def __init__(self):
        self.requests = []
        seen = self.requests

        class Handler(http.server.BaseHTTPRequestHandler):
            def _answer(self):
                seen.append((self.command, self.path))
                body = b'[]'
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_GET = do_POST = do_PATCH = do_PUT = do_DELETE = _answer

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.url = 'http://127.0.0.1:%d' % self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def forge():
    stub = _Forge()
    yield stub
    stub.close()


def _setup(tmp_path, forge, harness):
    fakebin = tmp_path / 'fakebin'
    fakebin.mkdir()
    calls = tmp_path / 'calls.log'
    calls.write_text('')
    for name in FAKES:
        fake = fakebin / name
        fake.write_text('#!/bin/sh\necho "%s $*" >> "%s"\nexit 1\n' % (name, calls))
        fake.chmod(0o755)
    token_cmd = tmp_path / 'token-cmd'
    token_cmd.write_text('#!/bin/sh\necho %s\n' % TOKEN)
    token_cmd.chmod(0o755)
    for d in ('home', 'fleet', 'work', 'tmp'):
        (tmp_path / d).mkdir()
    (tmp_path / 'repos.conf').write_text('')
    (tmp_path / 'followups.conf').write_text('')
    env = {
        'PATH': '%s:%s' % (fakebin, os.environ.get('PATH', '/usr/bin:/bin')),
        'HOME': str(tmp_path / 'home'),
        'TMPDIR': str(tmp_path / 'tmp'),
        'EUNOMIA_FLEET_DIR': str(tmp_path / 'fleet'),
        'FLEET_WORK_ROOT': str(tmp_path / 'work'),
        'FLEET_DB': str(tmp_path / 'fleet.db'),
        'FLEET_TOKEN_CMD': str(token_cmd),
        'FLEET_FORGEJO_URL': forge.url,
        'FLEET_NTFY_URL': forge.url + '/ntfy',
        'FLEET_FORGE_TIMEOUT': '5',
        'FLEET_SECRET_GUARD_CMD': str(fakebin / 'claude'),
        'FLEET_FOLLOWUP_RUNNER': harness,
    }
    subprocess.run([sys.executable, str(MIGRATE)], env=env, cwd=str(tmp_path),
                   capture_output=True, timeout=60)
    return env, calls, token_cmd


def _run(tmp_path, env):
    return subprocess.run(
        [sys.executable, str(BIN), 'triage',
         '--repos-conf', str(tmp_path / 'repos.conf'),
         '--conf', str(tmp_path / 'followups.conf')],
        env=env, cwd=str(tmp_path), capture_output=True, text=True, timeout=120)


@pytest.mark.covers('D1')
@pytest.mark.parametrize('harness', HARNESSES)
def test_non_claude_runner_starts_no_session_and_writes_nothing(tmp_path, forge, harness):
    env, calls, _ = _setup(tmp_path, forge, harness)
    proc = _run(tmp_path, env)
    out = proc.stdout + proc.stderr
    assert proc.returncode in (0, 2), out
    assert calls.read_text() == '', 'a model CLI or sudo was invoked: ' + calls.read_text()
    writes = [r for r in forge.requests if r[0] != 'GET' and not r[1].startswith('/ntfy')]
    assert writes == [], writes
    if proc.returncode == 2:
        assert harness in out, out


@pytest.mark.covers('D3')
@pytest.mark.parametrize('harness', HARNESSES)
def test_no_token_in_output_or_files(tmp_path, forge, harness):
    env, _, token_cmd = _setup(tmp_path, forge, harness)
    proc = _run(tmp_path, env)
    assert TOKEN not in proc.stdout
    assert TOKEN not in proc.stderr
    for path in tmp_path.rglob('*'):
        if path.is_file() and path != token_cmd:
            assert TOKEN.encode() not in path.read_bytes(), path

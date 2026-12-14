'''bin/fleet-merge refusals, observed against a fake forge.

Only what the declared-behaviour document states is asserted: exit 2 for a
missing or unknown subcommand and for a refused run, and that a refused run
merges nothing. A refused run must write nothing at all to the forge, which
also means no D1 title edit and no D2 close, comment or issue.
'''
import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
MERGE = ROOT / 'bin' / 'fleet-merge'
WRITE_METHODS = {'PATCH', 'PUT', 'DELETE'}


class _Forge:
    def __init__(self, login):
        self.login = login
        self.requests = []
        forge = self

        class Handler(BaseHTTPRequestHandler):
            def _reply(self):
                length = int(self.headers.get('Content-Length') or 0)
                if length:
                    self.rfile.read(length)
                forge.requests.append((self.command, self.path))
                path = self.path.split('?', 1)[0].rstrip('/')
                if self.command == 'GET' and path.endswith('/user'):
                    status = 200
                    body = {'login': forge.login, 'username': forge.login, 'id': 7}
                else:
                    status, body = 404, {'message': 'not found'}
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PATCH = do_PUT = do_DELETE = _reply

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.url = 'http://127.0.0.1:%d' % self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def writes(self):
        return [(m, p) for m, p in self.requests
                if m in WRITE_METHODS or (m == 'POST' and '/repos/' in p)]


@pytest.fixture
def forge():
    f = _Forge('implbot')
    yield f
    f.close()


def _helper(tmp_path, body):
    path = tmp_path / 'token-helper'
    path.write_text('#!/bin/sh\n' + body + '\n')
    path.chmod(0o755)
    return path


def _run(tmp_path, forge, helper, *args):
    home = tmp_path / 'home'
    home.mkdir(exist_ok=True)
    env = {
        'PATH': os.environ.get('PATH', '/usr/bin:/bin'),
        'HOME': str(home),
        'LANG': 'C.UTF-8',
        'TMPDIR': str(tmp_path),
        'FLEET_FORGEJO_URL': forge.url,
        'FLEET_MERGE_TOKEN_CMD': str(helper),
        'FLEET_DB': str(tmp_path / 'fleet.db'),
        'EUNOMIA_FLEET_DIR': str(tmp_path / 'fleet'),
        'FLEET_WORK_ROOT': str(tmp_path / 'work'),
        'FLEET_NTFY_URL': forge.url + '/ntfy',
    }
    return subprocess.run([sys.executable, str(MERGE), *args], env=env,
                          cwd=str(tmp_path), capture_output=True, text=True,
                          timeout=120)


def test_no_subcommand_exits_2_and_writes_nothing(tmp_path, forge):
    proc = _run(tmp_path, forge, _helper(tmp_path, 'echo test-token'))
    assert proc.returncode == 2, proc.stderr
    assert forge.writes() == []


def test_unknown_subcommand_exits_2_and_writes_nothing(tmp_path, forge):
    proc = _run(tmp_path, forge, _helper(tmp_path, 'echo test-token'), 'frobnicate')
    assert proc.returncode == 2, proc.stderr
    assert forge.writes() == []


def test_failing_token_helper_refuses_with_exit_2_and_writes_nothing(tmp_path, forge):
    proc = _run(tmp_path, forge, _helper(tmp_path, 'exit 1'), 'once')
    assert proc.returncode == 2, proc.stderr
    assert forge.writes() == []


def test_token_of_another_account_refuses_with_exit_2_and_writes_nothing(tmp_path, forge):
    # implbot is the author role, never the agent merger (ADR-0019 4).
    proc = _run(tmp_path, forge, _helper(tmp_path, 'echo test-token'), 'once')
    assert proc.returncode == 2, proc.stderr
    assert forge.writes() == []

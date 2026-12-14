"""bin/fleet-alarm: one push through angelia, from a program that loads
nothing else in bin/ (plan 0301 D3)."""
import importlib.machinery
import importlib.util
import json
import shutil
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
TOKEN = "double-token-0301"
BODY = "body-text-0301"
ANSWERS = {
    "sent1": (200, b'{"sent": 1}'),
    "sent0": (200, b'{"sent": 0}'),
    "404": (404, b'{"detail": "nobody"}'),
    "unreadable": (200, b"not json"),
}


class Double:
    def __init__(self, code=200, body=b'{"sent": 1}'):
        self.hits, self.answer = [], (code, body)
        outer = self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                outer.hits.append((self.headers.get("X-Angelia-Token"),
                                   json.loads(self.rfile.read(n) or b"{}")))
                self.send_response(outer.answer[0])
                self.end_headers()
                self.wfile.write(outer.answer[1])

            def log_message(self, *a):
                pass

        self.srv = HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_port}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


@pytest.fixture
def doubles():
    made = []

    def make(*a):
        d = Double(*a)
        made.append(d)
        return d
    yield make
    for d in made:
        d.close()


def _env(url, **extra):
    env = {"PATH": "/usr/bin:/bin", "FLEET_ANGELIA_APP": "app", "FLEET_ANGELIA_USER": "u",
           "FLEET_ANGELIA_TOKEN_CMD": f"echo {TOKEN}"}
    if url:
        env["FLEET_ANGELIA_URL"] = url
    env.update(extra)
    return env


def _alarm(path, env):
    return subprocess.run([sys.executable, str(path)], input=f"a title\n{BODY}", env=env,
                          capture_output=True, text=True, timeout=60)


def _send_angelia(env, monkeypatch):
    for k in ("FLEET_ANGELIA_URL", "FLEET_ANGELIA_APP", "FLEET_ANGELIA_USER",
              "FLEET_ANGELIA_TOKEN_CMD"):
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        if k.startswith("FLEET_"):
            monkeypatch.setenv(k, v)
    ldr = importlib.machinery.SourceFileLoader("orch_for_alarm", str(ROOT / "bin" / "orchestrator"))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("orch_for_alarm", ldr))
    ldr.exec_module(mod)
    return mod.send_angelia("a title", BODY)[0]


def test_it_sends_when_copied_alone_into_an_empty_directory(tmp_path, doubles):
    d = doubles()
    lone = tmp_path / "empty"
    lone.mkdir()
    shutil.copy(ROOT / "bin" / "fleet-alarm", lone / "fleet-alarm")
    r = _alarm(lone / "fleet-alarm", _env(d.url))
    assert r.returncode == 0, r.stderr
    assert [h[1] for h in d.hits] == [{"user": "u", "payload": {"title": "a title", "body": BODY}}]
    assert d.hits[0][0] == TOKEN


@pytest.mark.parametrize("answer", ["sent1", "sent0", "404", "unreadable", "no-url"])
def test_its_exit_code_agrees_with_send_angelias_delivered(answer, doubles, monkeypatch):
    if answer == "no-url":
        env = _env(None)
    else:
        env = _env(doubles(*ANSWERS[answer]).url)
    r = _alarm(ROOT / "bin" / "fleet-alarm", env)
    delivered = _send_angelia(env, monkeypatch)
    assert (r.returncode == 0) is delivered
    assert delivered is (answer == "sent1")


def test_http_200_alone_is_not_delivery(doubles):
    r = _alarm(ROOT / "bin" / "fleet-alarm", _env(doubles(200, b'{"sent": 0}').url))
    assert r.returncode == 1


def test_there_is_no_ntfy_fallback(doubles):
    angelia, ntfy = doubles(200, b'{"sent": 0}'), doubles()
    r = _alarm(ROOT / "bin" / "fleet-alarm", _env(angelia.url, FLEET_NTFY_URL=ntfy.url))
    assert r.returncode == 1 and ntfy.hits == []


@pytest.mark.parametrize("answer", ["sent1", "sent0", "404", "unreadable", "no-url"])
def test_the_token_and_the_body_never_appear_in_its_output(answer, doubles):
    env = _env(None if answer == "no-url" else doubles(*ANSWERS[answer]).url)
    r = _alarm(ROOT / "bin" / "fleet-alarm", env)
    assert TOKEN not in r.stdout + r.stderr and BODY not in r.stdout + r.stderr
    assert r.stdout.startswith("fleet-alarm: ")


def test_it_loads_no_file_from_bin():
    src = (ROOT / "bin" / "fleet-alarm").read_text()
    assert "SourceFileLoader" not in src and "BIN" not in src
    assert "FLEET_NTFY_URL" not in src.split('"""', 2)[2]


def test_a_redirect_is_not_followed_and_the_token_goes_nowhere_else(doubles):
    target = doubles()

    class Redirect(BaseHTTPRequestHandler):
        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            self.rfile.read(n)
            self.send_response(307)
            self.send_header("Location", f"{target.url}/api/v1/send")
            self.end_headers()

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), Redirect)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        r = _alarm(ROOT / "bin" / "fleet-alarm", _env(f"http://127.0.0.1:{srv.server_port}"))
    finally:
        srv.shutdown()
        srv.server_close()
    assert r.returncode == 1 and target.hits == []
    assert "HTTP 307" in r.stdout

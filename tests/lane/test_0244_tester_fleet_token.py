# Blackbox lane tests for plan 0244: the sub-opus tester spends the fleet's
# token (CLAUDE_CODE_OAUTH_TOKEN from FLEET_CLAUDE_TOKEN_CMD), never the stored
# /login, and a missing token refuses the lane.
#
# Every run is isolated: HOME, TMPDIR and the fleet's work areas point into
# pytest's tmp dir, every vendor CLI on PATH is a fake that records its argv and
# environment outside the lane's reach, the forge and ntfy URLs point at a local
# capture server, the read-only forge token helper is /usr/bin/false, the
# authoring one prints a stub, and ssh is /usr/bin/false.
#
# The fleet is a real one, so the lane passes its own gates and reaches the
# token gate and the spawn: the "forge" is a bare git repository under tmp_path
# holding a public plan with this id (FLEET_GIT_SSH_BASE is its parent
# directory), and the tester row and the `lane_run_cap` row are written with the
# fleet's own `fleet-models set` and `fleet-config set`.
#
# `sub-opus` is run as the plain command, `bin/fleet-lane <owner/repo> <plan>`:
# its adapter looks `claude` up on PATH, where the fake is. The other vendors'
# registry entries name an absolute binary (/opt/homebrew/bin/..., or
# /usr/bin/sandbox-exec in front of one), which no PATH can replace and which a
# test must never run for real. For those the lane is started by DRIVER below:
# it loads bin/fleet-lane, swaps that one runner's executable for the fake
# through the hook the program documents (`_orchestrator_module`), and calls its
# `main` with the same argv. Every gate and the child's environment are built by
# the program itself either way.
import json
import os
import re
import sqlite3
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
LANE = ROOT / 'bin' / 'fleet-lane'
BIN = ROOT / 'bin'
PLAN = '0244-the-claude-tester-spends-the-fleet-token'
REPO = 'operator/demo'
CAP = 'sub-opus=24,sub-antigravity=24,sub-codex=24,sub-muse=24'
# the fake each runner's executable is swapped for (DRIVER); sub-opus needs none
FAKE_FOR = {'sub-antigravity': 'antigravity', 'sub-codex': 'codex', 'sub-muse': 'muse'}
TOKEN = 'sk-ant-oat01-LANE0244SENTINEL-' + 'q7' * 16
HELPER_NOISE = 'HELPER0244NOISE-must-never-surface'
API_KEY = 'ANTHROPIC0244SENTINEL'
FORGE_TOKEN = 'FORGE0244SENTINEL'
VENDORS = ('claude', 'codex', 'gemini', 'antigravity', 'agy', 'muse')
# lane_run outcomes that can only follow a spawned vendor (fleet-lane's OUTCOMES).
SPAWNED = {'running', 'vendor-error', 'pr-opened', 'bad-result', 'timeout',
           'quota', 'no-tests', 'landing-failed'}

pytestmark = pytest.mark.skipif(not LANE.exists(), reason='bin/fleet-lane is absent')

FAKE_VENDOR = '''#!{python} -I
import json, os, sys, time
name = os.path.basename(sys.argv[0])
rec = {{'name': name, 'argv': sys.argv, 'env': dict(os.environ)}}
path = os.path.join({records!r}, '%s-%d-%d.json' % (name, os.getpid(), time.time_ns()))
with open(path, 'w') as f:
    json.dump(rec, f)
print(json.dumps({{'type': 'result', 'subtype': 'error', 'is_error': True,
                  'result': 'fake vendor for plan 0244'}}))
sys.exit(1)
'''

DRIVER = '''\
import importlib.machinery, importlib.util, sys
lane, runner, fake = sys.argv[1:4]
loader = importlib.machinery.SourceFileLoader('fleet_lane_0244', lane)
mod = importlib.util.module_from_spec(importlib.util.spec_from_loader('fleet_lane_0244', loader))
loader.exec_module(mod)
real_orch, real_adapters = mod._orchestrator_module, mod.build_adapters


def orchestrator():
    orch = real_orch()
    entry = orch.RUNNERS[runner]
    if entry.argv:
        orch.RUNNERS = dict(orch.RUNNERS)
        orch.RUNNERS[runner] = entry._replace(argv=(fake,) + tuple(entry.argv[1:]))
    return orch


def adapters(orch_mod):
    table = real_adapters(orch_mod)
    if table.get(runner, {}).get('argv'):
        table[runner] = dict(table[runner], argv=(fake,) + tuple(table[runner]['argv'][1:]))
    return table


mod._orchestrator_module = orchestrator
mod.build_adapters = adapters
sys.exit(mod.main(sys.argv[4:]))
'''

PLAN_TEXT = '''---
id: %s
zone: public
status: ready
---

# a plan the fixture forge carries

## 6. Resources

- docs/adr/0001-example.md, the one ADR this plan cites
''' % PLAN

HELPERS = {
    'token': '#!/bin/sh\necho ' + TOKEN + '\n',
    'fails': '#!/bin/sh\necho ' + HELPER_NOISE + '\necho ' + HELPER_NOISE + ' >&2\nexit 1\n',
    'empty': '#!/bin/sh\nexit 0\n',
}


class _Capture(BaseHTTPRequestHandler):
    def _handle(self):
        length = int(self.headers.get('Content-Length') or 0)
        body = self.rfile.read(length) if length else b''
        self.server.seen.append((self.command, self.path, body))
        self.send_response(200 if self.command == 'POST' and self.path.startswith('/ntfy') else 404)
        self.send_header('Content-Length', '0')
        self.end_headers()

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _handle

    def log_message(self, *args):
        pass


def _git(args, cwd, env):
    out = subprocess.run(['git', '-c', 'user.name=lane0244', '-c', 'user.email=lane0244@example.invalid',
                          *args], cwd=str(cwd), env=env, capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, 'fixture: git %s failed: %s' % (args, out.stderr)
    return out.stdout.strip()


def build_forge(world, env):
    """A bare repository standing in for the forge, with one commit on main
    that holds the plan. Returns that commit's sha."""
    src = world / 'src'
    for d in (src / 'plans', src / 'docs' / 'adr', src / 'tests'):
        d.mkdir(parents=True)
    _git(['init', '-q', '-b', 'main'], src, env)
    (src / 'plans' / (PLAN + '.md')).write_text(PLAN_TEXT)
    (src / 'docs' / 'adr' / '0001-example.md').write_text('# ADR-0001\n\nthe cited text.\n')
    (src / 'docs' / 'declared-behaviour.md').write_text(
        '# declared behaviour\n\nexits 0 on success, 1 otherwise.\n')
    (src / 'tests' / '.gitkeep').write_text('')
    _git(['add', '.'], src, env)
    _git(['commit', '-qm', 'root'], src, env)
    sha = _git(['rev-parse', 'HEAD'], src, env)
    owner, name = REPO.split('/')
    bare = world / 'forge' / owner / (name + '.git')
    bare.parent.mkdir(parents=True)
    _git(['clone', '-q', '--bare', str(src), str(bare)], world, env)
    return sha


def seed(env, cwd, runner):
    """Write the two rows the lane's gates read, with the fleet's own commands.
    Returns fleet-models' refusal text when it will not name `runner` a tester
    (None when the row was written)."""
    cap = subprocess.run([sys.executable, str(BIN / 'fleet-config'), 'set', 'lane_run_cap', CAP,
                          '--actor', 'lane0244'], cwd=str(cwd), env=env, stdin=subprocess.DEVNULL,
                         capture_output=True, text=True, timeout=120)
    assert cap.returncode == 0, 'fixture: fleet-config set lane_run_cap failed: ' + cap.stderr[-800:]
    row = subprocess.run([sys.executable, str(BIN / 'fleet-models'), 'set', REPO, 'tester', runner,
                          '--actor', 'lane0244'], cwd=str(cwd), env=env, stdin=subprocess.DEVNULL,
                         capture_output=True, text=True, timeout=120)
    if row.returncode == 0:
        return None
    return (row.stderr or row.stdout or 'exit %s' % row.returncode)[-800:]


def run_lane(base, runner, helper):
    world = base / 'world'
    harness = base / 'harness'
    records = harness / 'records'
    fakebin = harness / 'bin'
    for d in (world / 'home', world / 'tmp', world / 'fleet', world / 'work', records, fakebin):
        d.mkdir(parents=True, exist_ok=True)
    for name in VENDORS:
        p = fakebin / name
        p.write_text(FAKE_VENDOR.format(python=sys.executable, records=str(records)))
        p.chmod(0o755)
    helper_path = harness / ('token-helper-' + helper)
    helper_path.write_text(HELPERS[helper])
    helper_path.chmod(0o755)

    server = ThreadingHTTPServer(('127.0.0.1', 0), _Capture)
    server.seen = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = 'http://127.0.0.1:%d' % server.server_address[1]
    env = {
        'PATH': os.pathsep.join([str(fakebin), '/usr/bin', '/bin', '/usr/sbin', '/sbin']),
        'HOME': str(world / 'home'),
        'USER': 'lane0244',
        'LOGNAME': 'lane0244',
        'TMPDIR': str(world / 'tmp'),
        'LANG': 'C.UTF-8',
        'FLEET_DB': str(world / 'fleet.db'),
        'EUNOMIA_FLEET_DIR': str(world / 'fleet'),
        'FLEET_WORK_ROOT': str(world / 'work'),
        'FLEET_NTFY_URL': url + '/ntfy/lane0244',
        'FLEET_FORGEJO_URL': url,
        'FLEET_TOKEN_CMD': '/usr/bin/false',
        'FLEET_AUTHOR_TOKEN_CMD': 'echo lane0244-authoring-stub',
        'FLEET_GIT_SSH_BASE': str(world / 'forge'),
        'EUNOMIA_SESSION': 'lane0244',
        'GIT_SSH_COMMAND': '/usr/bin/false',
        'FLEET_CLAUDE_TOKEN_CMD': str(helper_path),
        'ANTHROPIC_API_KEY': API_KEY,
        'FORGEJO_TOKEN': FORGE_TOKEN,
    }
    try:
        sha = build_forge(world, env)
        seed_refusal = seed(env, world / 'work', runner)
        lane_argv = [REPO, PLAN, '--sha', sha, '--runner', runner]
        if runner in FAKE_FOR:
            driver = harness / 'driver.py'
            driver.write_text(DRIVER)
            command = [sys.executable, str(driver), str(LANE), runner,
                       str(fakebin / FAKE_FOR[runner])] + lane_argv
        else:
            command = [sys.executable, str(LANE)] + lane_argv
        proc = subprocess.run(command, cwd=str(world / 'work'), env=env, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=300)
    finally:
        server.shutdown()
        server.server_close()
    spawns = [json.loads(p.read_text()) for p in sorted(records.glob('*.json'))]
    return SimpleNamespace(
        rc=proc.returncode, stdout=proc.stdout, stderr=proc.stderr,
        tail=(proc.stdout + proc.stderr)[-1500:], world=world,
        helper=helper_path, spawns=spawns, seen=list(server.seen),
        seed_refusal=seed_refusal)


def pages_with(run, needle):
    raw = needle.encode()
    return [(m, p) for m, p, body in run.seen if raw in body or needle in p]


def files_containing(world, needle):
    raw = needle.encode()
    hits = []
    for p in world.rglob('*'):
        if p.is_file() and not p.is_symlink():
            try:
                if raw in p.read_bytes():
                    hits.append(str(p.relative_to(world)))
            except OSError:
                pass
    return hits


def spawned_rows(world):
    found = []
    for db in world.rglob('*.db'):
        try:
            con = sqlite3.connect('file:%s?mode=ro' % db, uri=True)
        except sqlite3.Error:
            continue
        try:
            cols = [r[1] for r in con.execute('PRAGMA table_info(lane_run)')]
            if 'outcome' in cols:
                found += [(db.name, r[0]) for r in con.execute('SELECT outcome FROM lane_run')
                          if r[0] in SPAWNED]
        except sqlite3.Error:
            pass
        finally:
            con.close()
    return found


@pytest.fixture(scope='module')
def lane(tmp_path_factory):
    runs = {}

    def get(runner, helper):
        key = (runner, helper)
        if key not in runs:
            runs[key] = run_lane(tmp_path_factory.mktemp('lane-%s-%s' % key), runner, helper)
        return runs[key]
    return get


def test_a_missing_sha_is_a_usage_error():
    proc = subprocess.run([sys.executable, str(LANE), REPO, PLAN, '--runner', 'sub-opus'],
                          capture_output=True, text=True, timeout=60,
                          env={'PATH': '/usr/bin:/bin', 'HOME': '/nonexistent'})
    assert proc.returncode == 2, proc.stderr


@pytest.mark.covers('D2')
@pytest.mark.parametrize('helper', ['fails', 'empty'])
def test_a_missing_token_refuses_the_sub_opus_lane_and_spawns_nothing(lane, helper):
    run = lane('sub-opus', helper)
    assert run.seed_refusal is None, run.seed_refusal
    assert run.rc == 1, run.tail
    # the refusal is the token gate's own: it names the variable and the helper
    # path (D2), so an exit 1 from any earlier gate does not pass for it
    assert 'FLEET_CLAUDE_TOKEN_CMD' in run.stderr, run.tail
    assert str(run.helper) in run.stderr, run.tail
    assert run.spawns == [], 'a vendor CLI ran without the fleet token: %r' % [
        s['name'] for s in run.spawns]
    assert spawned_rows(run.world) == []
    # and the same fleet, given a helper that prints a token, does spawn claude
    control = lane('sub-opus', 'token')
    assert [s for s in control.spawns if s['name'] == 'claude'], control.tail


@pytest.mark.covers('D2')
def test_a_refusal_never_repeats_the_helpers_output(lane):
    run = lane('sub-opus', 'fails')
    assert 'FLEET_CLAUDE_TOKEN_CMD' in run.stderr, run.tail
    assert HELPER_NOISE not in run.stdout + run.stderr
    assert pages_with(run, HELPER_NOISE) == []
    assert files_containing(run.world, HELPER_NOISE) == []


@pytest.mark.covers('D1', 'D2')
def test_every_claude_spawn_carries_the_fleet_token_and_no_api_key(lane):
    run = lane('sub-opus', 'token')
    assert run.seed_refusal is None, run.seed_refusal
    claudes = [s for s in run.spawns if s['name'] == 'claude']
    assert claudes, 'the sub-opus lane stopped before spawning claude (exit %s): %s' % (
        run.rc, run.tail)
    assert spawned_rows(run.world), run.tail
    for s in claudes:
        env = s['env']
        assert env.get('CLAUDE_CODE_OAUTH_TOKEN') == TOKEN
        assert 'ANTHROPIC_API_KEY' not in env
        assert 'FORGEJO_TOKEN' not in env
        assert API_KEY not in env.values()
        assert not any(TOKEN in a for a in s['argv'])


@pytest.mark.covers('D1')
def test_the_token_is_never_written_logged_or_paged(lane):
    run = lane('sub-opus', 'token')
    assert [s for s in run.spawns if s['name'] == 'claude'], run.tail
    assert TOKEN not in run.stdout + run.stderr
    assert pages_with(run, TOKEN) == []
    assert files_containing(run.world, TOKEN) == []


@pytest.mark.covers('D1')
@pytest.mark.parametrize('runner', ['sub-antigravity', 'sub-codex', 'sub-muse'])
def test_no_other_adapter_receives_the_token(lane, runner):
    run = lane(runner, 'token')
    for s in run.spawns:
        assert 'CLAUDE_CODE_OAUTH_TOKEN' not in s['env'], s['name']
        assert not any(TOKEN in v for v in s['env'].values()), s['name']
        assert not any(TOKEN in a for a in s['argv']), s['name']
    assert TOKEN not in run.stdout + run.stderr
    assert pages_with(run, TOKEN) == []
    assert files_containing(run.world, TOKEN) == []
    if run.seed_refusal is None:
        assert [s['name'] for s in run.spawns] == [FAKE_FOR[runner]], (
            'the %s lane stopped before spawning its vendor (exit %s): %s'
            % (runner, run.rc, run.tail))
    else:
        # `fleet-models` itself will not name this runner a tester, so no lane
        # of this fleet can give it a child at all: the refusal must be about
        # this runner, and the lane must then refuse without spawning anything.
        assert runner in run.seed_refusal, run.seed_refusal
        assert run.rc == 1, run.tail
        assert run.spawns == [], [s['name'] for s in run.spawns]
        assert spawned_rows(run.world) == []


@pytest.mark.covers('D3')
def test_the_test_lane_doc_names_the_fleet_token_for_sub_opus():
    doc = ROOT / 'docs' / 'test-lane.md'
    assert doc.exists()
    text = doc.read_text()
    paragraphs = [p for p in re.split(r'\n\s*\n', text) if 'sub-opus' in p]
    assert paragraphs, 'docs/test-lane.md has no sub-opus paragraph'
    assert any('CLAUDE_CODE_OAUTH_TOKEN' in p for p in paragraphs)
    assert '0244' in text or '2026-11-17' in text
    assert '/login' in text

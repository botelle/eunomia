# Blackbox tests for `fleet-steps follow` (plan 0291).
#
# Each test starts bin/fleet-steps as a child process against a temporary
# fleet directory and observes only its stdout lines and its exit code. The
# fleet directory comes from EUNOMIA_FLEET_DIR (plan 0291, section 3); FLEET_DB
# points at the fleet.db inside it too, since the contract lists FLEET_DB as
# read by bin/fleet-steps.
#
# The contract does not settle these, so the tests assume them (each is a gap
# in this lane's report):
# - a run-log line is `<RFC 3339 UTC time> <phase> <key=value>...`;
# - an events.jsonl line is one JSON object carrying `ts` and `type`;
# - the command sees an append once SETTLE seconds have passed since it started.

import json
import os
import queue
import re
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
FLEET_STEPS = ROOT / 'bin' / 'fleet-steps'
FLEET_DB_MIGRATE = ROOT / 'bin' / 'fleet-db-migrate'
FIXTURE = ROOT / 'tests' / 'fixtures' / 'fleet-steps' / 'follow.jsonl'

BOUND = 2.0  # D1: a change leaves within two seconds of its cause
SETTLE = 1.5  # no readiness signal is declared
QUIET = 1.0  # how long to listen for lines that must not come

REPO = 'operator/intakeapp'
PLAN = '0029-a-technical-plan-is-filed-only-after-its-author-reviewed-it'
OLD = '2026-12-06T00:00:00Z'
BAIT = 'BAIT0291'

KEYS = {'ts', 'repo', 'plan', 'step', 'state', 'pull_request', 'filing_pull_request'}
REQUIRED = KEYS - {'filing_pull_request'}
STATES = {'empty', 'running', 'waiting', 'completed', 'failed', 'skipped', 'unknown'}
TIME_RE = re.compile(r'^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}([.][0-9]+)?(Z|[+-][0-9]{2}:[0-9]{2})$')
ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]*(/[A-Za-z0-9][A-Za-z0-9._-]*)?$')

BRANCH_LOG = 'branch--operator-intakeapp--0029.log'
LANE_LOG = 'lane--operator-intakeapp--0029.log'
TRIAGE_LOG = 'triage--operator-intakeapp--0029.log'
BRANCH_FIRST = ('start', 'repo=' + REPO, 'plan=' + PLAN, 'lease=L-0291')
GATE_FIRST = ('gate-start', 'repo=' + REPO, 'plan=' + PLAN)
ARGV = 'argv=["claude","-p","--model","opus"]'

# Every step D2's table names.
D2_STEPS = {
    'ignition', 'implementation-lane', 'implementation-session', 'ci', 'review',
    'merge-code', 'meeting', 'test-lane', 'tester', 'test-pull-request', 'mediator',
    'follow-up', 'plan-review', 'planning', 'merge-plan', 'second-approval',
}


def now_ts():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def parse_ts(text):
    return datetime.fromisoformat(text.replace('Z', '+00:00'))


def log_line(ts, *words):
    return ' '.join((ts,) + words) + '\n'


def event_line(ts, kind):
    # The shape fleet-emit writes for fleet-watch's plan-blocked event: the plan rides
    # in `detail.plan` (bin/fleet-watch, the `emit("plan-blocked", ...)` call), never
    # at the top level.
    record = {'ts': ts, 'actor': 's-0291', 'type': kind, 'repo': REPO, 'pr': None, 'sha': None,
              'lease': None,
              'detail': {'plan': PLAN, 'dependency': 'owner:lane-0291', 'form': 'owner',
                         'reason': 'waiting on the owner', 'detail': '-'}}
    return json.dumps(record, separators=(',', ':')) + '\n'


def append(path, text):
    began = time.monotonic()
    with open(path, 'ab') as fh:
        fh.write(text.encode())
    return began


class Fleet:
    def __init__(self, root):
        self.root = root
        self.logs = root / 'work' / 'logs'
        self.logs.mkdir(parents=True)
        self.events = root / 'events.jsonl'
        self.events.write_bytes(b'')
        self.db = root / 'fleet.db'
        self.env = dict(os.environ, EUNOMIA_FLEET_DIR=str(root), FLEET_DB=str(self.db))
        self.has_db = False
        self.followers = []

    def log(self, name, *lines):
        path = self.logs / name
        path.write_text(''.join(lines))
        return path

    def snapshot(self):
        return {str(p.relative_to(self.root)): p.read_bytes()
                for p in sorted(self.root.rglob('*')) if p.is_file()}


class Follower:
    def __init__(self, fleet, *args):
        self.proc = subprocess.Popen(
            [sys.executable, str(FLEET_STEPS), 'follow', *args],
            cwd=str(fleet.root.parent), env=fleet.env,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.lines = queue.Queue()
        self.errors = []
        threading.Thread(target=self._pump, daemon=True).start()
        threading.Thread(target=self._drain, daemon=True).start()

    def _pump(self):
        for raw in iter(self.proc.stdout.readline, b''):
            self.lines.put((time.monotonic(), raw.decode('utf-8', 'replace')))

    def _drain(self):
        for raw in iter(self.proc.stderr.readline, b''):
            self.errors.append(raw.decode('utf-8', 'replace'))

    def stderr(self):
        return ''.join(self.errors)

    def take(self, seconds, count=None):
        got = []
        end = time.monotonic() + seconds
        while count is None or len(got) < count:
            left = end - time.monotonic()
            if left <= 0:
                break
            try:
                got.append(self.lines.get(timeout=left))
            except queue.Empty:
                break
        return got

    def stop(self, sig=signal.SIGTERM, seconds=10.0):
        if self.proc.poll() is None:
            self.proc.send_signal(sig)
        try:
            return self.proc.wait(timeout=seconds)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
            return None


@pytest.fixture(scope='module')
def db_template(tmp_path_factory):
    where = tmp_path_factory.mktemp('fleet-db-template')
    db = where / 'fleet.db'
    env = dict(os.environ, EUNOMIA_FLEET_DIR=str(where), FLEET_DB=str(db))
    try:
        done = subprocess.run([sys.executable, str(FLEET_DB_MIGRATE)], cwd=str(where), env=env,
                              capture_output=True, timeout=120)
    except subprocess.TimeoutExpired:
        return None
    if done.returncode != 0 or not db.is_file():
        return None
    return db.read_bytes()


@pytest.fixture(scope='module')
def step_ids(tmp_path_factory):
    where = tmp_path_factory.mktemp('fleet-steps-list')
    env = dict(os.environ, EUNOMIA_FLEET_DIR=str(where), FLEET_DB=str(where / 'fleet.db'))
    done = subprocess.run([sys.executable, str(FLEET_STEPS), 'list', '--format', 'json'],
                          cwd=str(where), env=env, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return {step['id'] for step in json.loads(done.stdout)['steps']}


@pytest.fixture
def fleet(tmp_path, db_template):
    made = Fleet(tmp_path / 'fleet')
    if db_template is not None:
        made.db.write_bytes(db_template)
        made.has_db = True
    yield made
    for follower in made.followers:
        follower.stop(signal.SIGKILL, 5.0)


def start(fleet, *args):
    follower = Follower(fleet, *args)
    fleet.followers.append(follower)
    time.sleep(SETTLE)
    assert follower.proc.poll() is None, (
        'follow exited before any input: rc=%s stderr=%s' % (follower.proc.returncode, follower.stderr()))
    return follower


def collect(follower, began, count):
    # Wait past the bound so a late line is reported as late, not as missing.
    got = follower.take(began + BOUND + 2.0 - time.monotonic(), count)
    return got + follower.take(QUIET)


def late(got, began):
    return [raw for at, raw in got if at - began > BOUND]


def check_line(raw, step_ids):
    try:
        line = json.loads(raw)
    except ValueError:
        pytest.fail('not one JSON object per line: %r' % raw)
    assert isinstance(line, dict), raw
    assert set(line) <= KEYS, 'keys beyond D1: %r' % raw
    assert REQUIRED <= set(line), 'keys of D1 missing: %r' % raw
    assert isinstance(line['ts'], str) and TIME_RE.match(line['ts']), raw
    parse_ts(line['ts'])
    assert line['state'] in STATES, raw
    assert line['step'] in step_ids, raw
    assert isinstance(line['repo'], str) and ID_RE.match(line['repo']), raw
    if line['plan'] is None:
        assert type(line.get('filing_pull_request')) is int, raw
    else:
        assert isinstance(line['plan'], str) and ID_RE.match(line['plan']), raw
    assert line['pull_request'] is None or type(line['pull_request']) is int, raw
    for value in line.values():
        if isinstance(value, str):
            assert TIME_RE.match(value) or value in STATES or ID_RE.match(value), raw
        else:
            assert value is None or type(value) is int, raw
    return line


def changes(got, step_ids):
    return [check_line(raw, step_ids) for _, raw in got]


def pairs(lines):
    return [(line['step'], line['state']) for line in lines]


B, L, T = 'branch', 'lane', 'triage'
FILES = {B: (BRANCH_LOG, BRANCH_FIRST), L: (LANE_LOG, GATE_FIRST), T: (TRIAGE_LOG, GATE_FIRST)}
ROWS = [
    (B, BRANCH_FIRST, [('ignition', 'completed'), ('implementation-lane', 'running')], None),
    (B, ('routed', 'runner=sub-sonnet'), [('implementation-lane', 'completed')], None),
    (B, ('implementer-start', 'runner=sub-sonnet'), [('implementation-session', 'running')], None),
    (B, ('verified', 'pr=142', 'detail=-'), [('implementation-session', 'completed')], 142),
    (B, ('unverified', 'pr=-', 'detail=tests-failed'), [('implementation-session', 'failed')], None),
    (B, ('ci-waiting', 'sha=994d935f'), [('ci', 'running')], None),
    (B, ('ci-resolved', 'sha=994d935f', 'state=success', 'waited=420', 'checks=9'), [('ci', 'completed')], None),
    (B, ('ci-resolved', 'sha=994d935f', 'state=failure', 'waited=420', 'checks=9'), [('ci', 'failed')], None),
    (B, ('review-dispatch', 'pr=142'), [('review', 'running')], None),
    (B, ('review-approved', 'pr=142', 'rounds=2', 'sha=454c2c20'),
     [('review', 'completed'), ('merge-code', 'waiting')], None),
    (B, ('review-stopped', 'pr=142'), [('review', 'failed')], None),
    (B, ('steward-end', 'pr=142', 'state=merged', 'released=True'), [('merge-code', 'completed')], None),
    (B, ('meeting-done', 'pr=142'), [('meeting', 'completed')], None),
    (B, ('meeting-refused', 'pr=120', 'code=1'), [('meeting', 'failed')], None),
    (L, GATE_FIRST, [('test-lane', 'running')], None),
    (L, ('bundle', 'sha=994d935f', 'bytes=2048'), [('test-lane', 'completed')], None),
    (L, ('refused', 'reason=no-tests'), [('test-lane', 'failed')], None),
    (L, ('spawn', ARGV), [('tester', 'running')], None),
    (L, ('result', 'files=2', 'gaps=12'), [('tester', 'completed')], None),
    (L, ('spawn-exit', 'rc=1'), [('tester', 'failed')], None),
    (L, ('pr', 'number=163', 'branch=lane/0029'), [('test-pull-request', 'completed')], 163),
    (T, ('spawn', ARGV), [('mediator', 'running')], None),
    (T, ('verified', 'items=3'), [('mediator', 'completed')], None),
    (T, ('defect-issue-create', 'status=201'), [('follow-up', 'completed')], None),
    (T, ('undetermined-issue-create', 'status=201'), [('follow-up', 'completed')], None),
]
ROW_IDS = ['%s-%s-%d' % (kind, words[0], n) for n, (kind, words, _, _) in enumerate(ROWS)]


@pytest.mark.covers('D1', 'D2')
def test_every_step_d2_names_is_an_id_of_the_list(step_ids):
    assert sorted(D2_STEPS - step_ids) == []


@pytest.mark.covers('D1', 'D2', 'DoD1')
@pytest.mark.parametrize('kind,words,expected,pull_request', ROWS, ids=ROW_IDS)
def test_a_run_log_line_comes_out_as_its_change(fleet, step_ids, kind, words, expected, pull_request):
    name, first = FILES[kind]
    # The line that names the plan is already in the file, unless it is the line under test.
    path = fleet.log(name, '' if words == first else log_line(OLD, *first))
    follower = start(fleet)
    ts = now_ts()
    began = append(path, log_line(ts, *words))
    got = collect(follower, began, len(expected))
    lines = changes(got, step_ids)
    assert sorted(pairs(lines)) == sorted(expected), (got, follower.stderr())
    assert late(got, began) == []
    for line in lines:
        assert (line['repo'], line['plan']) == (REPO, PLAN)
        assert parse_ts(line['ts']) == parse_ts(ts)
        if pull_request is not None:
            assert line['pull_request'] == pull_request


@pytest.mark.covers('D1', 'D2', 'DoD2')
def test_a_plan_blocked_event_comes_out_as_ignition_waiting(fleet, step_ids):
    follower = start(fleet)
    ts = now_ts()
    began = append(fleet.events, event_line(ts, 'plan-blocked'))
    got = collect(follower, began, 1)
    lines = changes(got, step_ids)
    assert pairs(lines) == [('ignition', 'waiting')], (got, follower.stderr())
    assert late(got, began) == []
    assert parse_ts(lines[0]['ts']) == parse_ts(ts)


def _pull_request_ddl():
    # fleet-db-migrate does not build `pull_request`; bin/fleet-collect does, with this
    # statement. Read it from there so the table has the real shape.
    text = (ROOT / 'bin' / 'fleet-collect').read_text()
    found = re.search(r'CREATE TABLE IF NOT EXISTS pull_request \(.*?\n\);', text, re.S)
    assert found, 'bin/fleet-collect no longer creates pull_request'
    return found.group(0)


FILING = 171
JOB_TS = 1764547200.0  # 2025-12-01T00:00:00Z; plan_review_job times are epoch REAL


# The plan_review_job row is keyed by repo and the filing pull request; the plan is
# known through that pull request once it has merged with a `Plan:` marker. Before
# then the change names no plan and carries filing_pull_request instead.
@pytest.mark.covers('D1', 'D2', 'DoD2')
@pytest.mark.parametrize('filing_state,plan', [('open', None), ('merged', PLAN)],
                         ids=['filing-open', 'filing-merged'])
def test_a_plan_review_job_state_change_comes_out_as_plan_review(fleet, step_ids, filing_state, plan):
    assert fleet.has_db, 'bin/fleet-db-migrate built no fleet.db to hold plan_review_job'
    con = sqlite3.connect(str(fleet.db))
    try:
        con.executescript(_pull_request_ddl())
        merged = '2025-12-01T00:00:00Z' if filing_state == 'merged' else None
        con.execute(
            'INSERT INTO pull_request (repo, number, state, opened_at, closed_at, merged_at, '
            'author, plan_marker, intakebot_marker, forge_updated_at, created_at, updated_at) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)',
            (REPO, FILING, filing_state, '2025-11-30T00:00:00Z', merged, merged, 'intakebot',
             PLAN, '2025-12-01T00:00:00Z', JOB_TS, JOB_TS))
        con.execute(
            'INSERT INTO plan_review_job (id, repo, pr, head_sha, state, attempts, created_at, '
            'updated_at) VALUES (?, ?, ?, ?, ?, 0, ?, ?)',
            ('job-0291', REPO, FILING, '994d935f', 'queued', JOB_TS, JOB_TS))
        con.commit()
    finally:
        con.close()
    follower = start(fleet)
    # Nothing already in the table is printed without --since.
    quiet = follower.take(QUIET)
    assert quiet == [], (quiet, follower.stderr())
    ts = now_ts()
    began = time.monotonic()
    con = sqlite3.connect(str(fleet.db))
    try:
        con.execute('UPDATE plan_review_job SET state = ?, updated_at = ? WHERE id = ?',
                    ('held', parse_ts(ts).timestamp(), 'job-0291'))
        con.commit()
    finally:
        con.close()
    got = collect(follower, began, 1)
    lines = changes(got, step_ids)
    assert pairs(lines) == [('plan-review', 'waiting')], (got, follower.stderr())
    line = lines[0]
    assert (line['repo'], line['plan'], line['pull_request']) == (REPO, plan, FILING)
    if plan is None:
        assert line['filing_pull_request'] == FILING
    assert parse_ts(line['ts']) == parse_ts(ts)
    assert late(got, began) == []


@pytest.mark.covers('D2', 'DoD3')
def test_a_line_the_table_does_not_name_prints_nothing(fleet, step_ids):
    branch = fleet.log(BRANCH_LOG, log_line(OLD, *BRANCH_FIRST))
    lane = fleet.log(LANE_LOG, log_line(OLD, *GATE_FIRST))
    triage = fleet.log(TRIAGE_LOG)
    follower = start(fleet)
    ts = now_ts()
    append(branch, log_line(ts, 'implementer-exit', 'rc=1'))
    append(branch, log_line(ts, 'implementer-exit', 'rc=0'))
    append(branch, log_line(ts, 'steward-start', 'pr=142'))
    append(branch, log_line(ts, 'steward-end', 'pr=142', 'state=closed', 'released=True'))
    append(lane, log_line(ts, 'spawn-exit', 'rc=0'))
    # A triage log's gate-start names its plan; the triage part of D2 has no row for it.
    append(triage, log_line(ts, *GATE_FIRST))
    append(triage, log_line(ts, 'defect-issue-create', 'status=500'))
    append(triage, log_line(ts, 'undetermined-issue-create', 'status=422'))
    append(fleet.events, event_line(ts, 'plan-dispatched'))
    quiet = follower.take(BOUND + QUIET)
    assert quiet == [], (quiet, follower.stderr())
    # The command is still reading: a named line after them comes out.
    began = append(branch, log_line(now_ts(), 'routed', 'runner=sub-sonnet'))
    got = collect(follower, began, 1)
    assert pairs(changes(got, step_ids)) == [('implementation-lane', 'completed')], (got, follower.stderr())


@pytest.mark.covers('DoD4')
def test_a_line_written_in_two_parts_prints_once_after_its_newline(fleet, step_ids):
    branch = fleet.log(BRANCH_LOG, log_line(OLD, *BRANCH_FIRST))
    follower = start(fleet)
    ts = now_ts()
    # Cut inside the state word: read as a whole line it would say ci failed.
    append(branch, '%s ci-resolved sha=994d935f state=succ' % ts)
    early = follower.take(BOUND + QUIET)
    assert early == [], early
    began = append(branch, 'ess waited=420 checks=9\n')
    got = collect(follower, began, 1)
    lines = changes(got, step_ids)
    assert pairs(lines) == [('ci', 'completed')], (got, follower.stderr())
    assert late(got, began) == []
    assert parse_ts(lines[0]['ts']) == parse_ts(ts)


@pytest.mark.covers('DoD5')
def test_a_log_created_after_start_is_followed_from_its_first_line(fleet, step_ids):
    follower = start(fleet)
    ts = now_ts()
    began = time.monotonic()
    fleet.log(BRANCH_LOG, log_line(ts, *BRANCH_FIRST), log_line(ts, 'routed', 'runner=sub-sonnet'))
    fleet.log(LANE_LOG, log_line(ts, *GATE_FIRST), log_line(ts, 'spawn', ARGV))
    expected = [('ignition', 'completed'), ('implementation-lane', 'running'),
                ('implementation-lane', 'completed'), ('test-lane', 'running'), ('tester', 'running')]
    got = collect(follower, began, len(expected))
    found = pairs(changes(got, step_ids))
    assert sorted(found) == sorted(expected), (got, follower.stderr())
    assert found.index(('implementation-lane', 'running')) < found.index(('implementation-lane', 'completed'))
    assert late(got, began) == []


@pytest.mark.covers('DoD6')
def test_without_since_lines_already_in_the_files_print_nothing(fleet, step_ids):
    branch = fleet.log(BRANCH_LOG, log_line(OLD, *BRANCH_FIRST), log_line(OLD, 'routed', 'runner=sub-sonnet'),
                       log_line(OLD, 'verified', 'pr=142', 'detail=-'))
    fleet.log(LANE_LOG, log_line(OLD, *GATE_FIRST), log_line(OLD, 'spawn', ARGV))
    fleet.events.write_text(event_line(OLD, 'plan-blocked'))
    follower = start(fleet)
    quiet = follower.take(BOUND + QUIET)
    assert quiet == [], (quiet, follower.stderr())
    began = append(branch, log_line(now_ts(), 'ci-waiting', 'sha=994d935f'))
    got = collect(follower, began, 1)
    assert pairs(changes(got, step_ids)) == [('ci', 'running')], (got, follower.stderr())


@pytest.mark.covers('D1', 'DoD6')
def test_with_since_earlier_changes_print_first_oldest_first_each_once(fleet, step_ids):
    branch = fleet.log(BRANCH_LOG,
                       log_line('2026-12-06T00:00:00Z', *BRANCH_FIRST),
                       log_line('2026-12-06T00:00:10Z', 'routed', 'runner=sub-sonnet'),
                       log_line('2026-12-06T00:00:30Z', 'implementer-start', 'runner=sub-sonnet'))
    fleet.log(LANE_LOG,
              log_line('2026-12-06T00:00:05Z', *GATE_FIRST),
              log_line('2026-12-06T00:00:20Z', 'spawn', ARGV))
    follower = start(fleet, '--since', '2026-12-06T00:00:05Z')
    got = follower.take(BOUND + 2.0, 4) + follower.take(QUIET + 1.0)
    lines = changes(got, step_ids)
    assert [(parse_ts(line['ts']), line['step'], line['state']) for line in lines] == [
        (parse_ts('2026-12-06T00:00:05Z'), 'test-lane', 'running'),
        (parse_ts('2026-12-06T00:00:10Z'), 'implementation-lane', 'completed'),
        (parse_ts('2026-12-06T00:00:20Z'), 'tester', 'running'),
        (parse_ts('2026-12-06T00:00:30Z'), 'implementation-session', 'running'),
    ], (got, follower.stderr())
    # Then it goes on with what comes after.
    began = append(branch, log_line(now_ts(), 'ci-waiting', 'sha=994d935f'))
    got = collect(follower, began, 1)
    assert pairs(changes(got, step_ids)) == [('ci', 'running')], (got, follower.stderr())


@pytest.mark.covers('D1', 'DoD8')
def test_no_printed_line_holds_free_text(fleet, step_ids):
    branch = fleet.log(BRANCH_LOG, log_line(OLD, *BRANCH_FIRST))
    lane = fleet.log(LANE_LOG, log_line(OLD, *GATE_FIRST))
    follower = start(fleet)
    ts = now_ts()
    bait_argv = 'argv=["claude","-p","--model","opus","/Users/someone/%s-argv"]' % BAIT
    began = append(lane, log_line(ts, 'spawn', bait_argv))
    append(lane, log_line(ts, 'refused', 'reason=%s-reason' % BAIT))
    append(branch, log_line(ts, 'unverified', 'pr=-', 'detail=%s-detail' % BAIT))
    got = collect(follower, began, 3)
    lines = changes(got, step_ids)
    assert sorted(pairs(lines)) == sorted([('tester', 'running'), ('test-lane', 'failed'),
                                           ('implementation-session', 'failed')]), (got, follower.stderr())
    for _, raw in got:
        assert BAIT not in raw, raw
        assert '/Users/' not in raw, raw


@pytest.mark.covers('D1', 'DoD9')
def test_sigterm_exits_0_and_leaves_every_file_as_it_was(fleet, step_ids):
    assert fleet.has_db, 'bin/fleet-db-migrate built no fleet.db to compare'
    fleet.log(BRANCH_LOG, log_line('2026-12-06T00:00:00Z', *BRANCH_FIRST),
              log_line('2026-12-06T00:00:10Z', 'routed', 'runner=sub-sonnet'))
    fleet.log(LANE_LOG, log_line('2026-12-06T00:00:05Z', *GATE_FIRST))
    fleet.events.write_text(event_line('2026-12-06T00:00:15Z', 'plan-blocked'))
    before = fleet.snapshot()
    follower = start(fleet, '--since', '2026-12-06T00:00:00Z')
    seen = follower.take(BOUND + 2.0, 5)
    assert seen, 'follow --since printed nothing for the earlier changes: %s' % follower.stderr()
    assert follower.stop(signal.SIGTERM) == 0, follower.stderr()
    after = fleet.snapshot()
    assert [name for name, data in before.items() if after.get(name) != data] == []


@pytest.mark.covers('D1')
def test_sigint_exits_0(fleet):
    follower = start(fleet)
    assert follower.stop(signal.SIGINT) == 0, follower.stderr()


@pytest.mark.covers('D1')
def test_follow_creates_no_file_under_the_fleet_directory(fleet, step_ids):
    branch = fleet.log(BRANCH_LOG, log_line(OLD, *BRANCH_FIRST))
    before = fleet.snapshot()
    follower = start(fleet)
    began = append(branch, log_line(now_ts(), 'routed', 'runner=sub-sonnet'))
    assert pairs(changes(collect(follower, began, 1), step_ids)) == [('implementation-lane', 'completed')]
    assert follower.stop() == 0, follower.stderr()
    after = fleet.snapshot()
    # A read-only SQLite reader of a WAL database may make its shared-memory index and an empty log.
    made = [name for name in sorted(set(after) - set(before))
            if not (name == 'fleet.db-shm' or (name == 'fleet.db-wal' and after[name] == b''))]
    assert made == []
    if fleet.has_db:
        assert after['fleet.db'] == before['fleet.db']


@pytest.mark.covers('D1')
@pytest.mark.parametrize('args', [['--bogus'], ['--since'], ['extra-argument']])
def test_follow_refuses_an_argument_d1_does_not_name(fleet, args):
    try:
        done = subprocess.run([sys.executable, str(FLEET_STEPS), 'follow', *args],
                              cwd=str(fleet.root.parent), env=fleet.env, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=15)
    except subprocess.TimeoutExpired:
        pytest.fail('follow %s ran on instead of refusing' % ' '.join(args))
    assert done.returncode == 2, done.stderr
    assert done.stdout == ''


@pytest.mark.covers('D1')
def test_the_case_c_fixture_has_the_line_shape_of_d1(step_ids):
    assert FIXTURE.is_file()
    raws = [raw for raw in FIXTURE.read_text().splitlines() if raw.strip()]
    assert raws
    for raw in raws:
        line = check_line(raw, step_ids)
        assert (line['repo'], line['plan']) == (REPO, PLAN), raw

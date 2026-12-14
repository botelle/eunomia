# Plan 0263 D2, blackbox: fleet-credits can store that a spend is estimated.
# Every check drives bin/fleet-credits (and bin/fleet-db-migrate) as a
# subprocess against a scratch FLEET_DB, and reads the database only by
# introspection, as DoD8 asks.
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CREDITS = ROOT / 'bin' / 'fleet-credits'
MIGRATE = ROOT / 'bin' / 'fleet-db-migrate'
SPEND_TABLES = ('credit_spend', 'credit_job_spend')
REPO = 'operator/lane-scratch'
PR = 263


def _env(tmp_path):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(('FLEET_', 'EUNOMIA_'))}
    for name in ('home', 'fleet', 'work'):
        (tmp_path / name).mkdir(exist_ok=True)
    env['FLEET_DB'] = str(tmp_path / 'fleet.db')
    env['EUNOMIA_FLEET_DIR'] = str(tmp_path / 'fleet')
    env['FLEET_WORK_ROOT'] = str(tmp_path / 'work')
    env['HOME'] = str(tmp_path / 'home')
    env.setdefault('USER', 'lane-tester')
    return env


def _run(prog, args, env):
    return subprocess.run([sys.executable, str(prog), *args], env=env,
                          stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, timeout=120)


def _credits(args, env):
    return _run(CREDITS, args, env)


def _record_args(session, usd, estimated=False, dry_run=False):
    args = ['record', '--repo', REPO, '--pr', str(PR),
            '--model', 'claude-fable-5-2', '--usd', usd, '--session', session]
    if estimated:
        args.append('--estimated')
    if dry_run:
        args.append('--dry-run')
    return args


def _record(env, session, usd, estimated=False):
    done = _credits(_record_args(session, usd, estimated), env)
    assert done.returncode == 0, (done.returncode, done.stdout, done.stderr)
    return done


def _columns(db, table):
    conn = sqlite3.connect(db)
    try:
        return {row[1]: row for row in conn.execute(f'PRAGMA table_info({table})')}
    finally:
        conn.close()


def _query(db, sql):
    conn = sqlite3.connect(db)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def _spend_flags(db):
    return [row[0] for row in _query(db, 'SELECT estimated FROM credit_spend ORDER BY rowid')]


def _ensure_tables(env):
    # fleet-db-migrate's rc is not asserted: another owner may fail in a scratch env.
    _run(MIGRATE, [], env)
    done = _credits(['status', '--json'], env)
    assert done.returncode == 0, (done.stdout, done.stderr)


def _numbers(obj, key_ok):
    found = []

    def walk(node, key):
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, str(k))
        elif isinstance(node, list):
            for v in node:
                walk(v, key)
        elif isinstance(node, (int, float)) and not isinstance(node, bool):
            if key_ok(key.lower()):
                found.append(float(node))

    walk(obj, '')
    return found


def _near(values, target):
    return any(abs(v - target) < 1e-6 for v in values)


@pytest.mark.covers('D2', 'DoD6')
@pytest.mark.parametrize('sub', ['record', 'record-job'])
def test_spend_subcommands_accept_estimated_flag(tmp_path, sub):
    done = _credits([sub, '--help'], _env(tmp_path))
    assert done.returncode == 0, done.stderr
    assert '--estimated' in done.stdout


@pytest.mark.covers('D2', 'DoD8')
@pytest.mark.parametrize('table', SPEND_TABLES)
def test_live_schema_has_estimated_not_null_default_zero(tmp_path, table):
    env = _env(tmp_path)
    _ensure_tables(env)
    cols = _columns(env['FLEET_DB'], table)
    assert cols, f'{table} does not exist after fleet-db-migrate and fleet-credits status'
    assert 'estimated' in cols, sorted(cols)
    _, _, ctype, notnull, default, _ = cols['estimated']
    assert ctype.upper() == 'INTEGER'
    assert notnull == 1
    assert str(default).replace('(', '').replace(')', '').strip() == '0'


@pytest.mark.covers('D2', 'DoD6')
def test_record_stores_one_with_flag_and_zero_without(tmp_path):
    env = _env(tmp_path)
    _record(env, 'lane-0263-plain', '0.25')
    _record(env, 'lane-0263-est', '0.50', estimated=True)
    assert _spend_flags(env['FLEET_DB']) == [0, 1]


@pytest.mark.covers('D2')
def test_record_dry_run_with_estimated_writes_nothing(tmp_path):
    env = _env(tmp_path)
    _record(env, 'lane-0263-plain', '0.25')
    before = _spend_flags(env['FLEET_DB'])
    done = _credits(_record_args('lane-0263-dry', '0.50', estimated=True, dry_run=True), env)
    assert done.returncode == 0, (done.stdout, done.stderr)
    assert _spend_flags(env['FLEET_DB']) == before


@pytest.mark.covers('D2', 'DoD6')
def test_existing_database_without_column_gains_it_and_keeps_rows(tmp_path):
    if sqlite3.sqlite_version_info < (3, 35, 0):
        pytest.skip('building the old schema needs ALTER TABLE DROP COLUMN (SQLite 3.35)')
    env = _env(tmp_path)
    db = env['FLEET_DB']
    _record(env, 'lane-0263-old-1', '0.25')
    _record(env, 'lane-0263-old-2', '0.75')

    # Turn the database back into one written before plan 0263.
    existing = {}
    conn = sqlite3.connect(db)
    try:
        for table in SPEND_TABLES:
            names = {r[1] for r in conn.execute(f'PRAGMA table_info({table})')}
            if not names:
                continue
            if 'estimated' in names:
                conn.execute(f'ALTER TABLE {table} DROP COLUMN estimated')
            existing[table] = conn.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
        conn.commit()
    finally:
        conn.close()
    assert existing.get('credit_spend') == 2
    for table in existing:
        assert 'estimated' not in _columns(db, table)

    done = _credits(['status', '--json'], env)
    assert done.returncode == 0, (done.stdout, done.stderr)
    _record(env, 'lane-0263-new', '0.50', estimated=True)

    for table, count in existing.items():
        cols = _columns(db, table)
        assert 'estimated' in cols, f'{table} did not regain the column'
        assert cols['estimated'][3] == 1, f'{table}.estimated is not NOT NULL'
        rows = _query(db, f'SELECT COUNT(*) FROM {table}')[0][0]
        if table == 'credit_spend':
            assert rows == count + 1
        else:
            assert rows == count
    assert _spend_flags(db) == [0, 0, 1]


@pytest.mark.covers('D2', 'DoD7')
def test_status_json_reports_estimated_share_and_counts_it_in_spend(tmp_path):
    env = _env(tmp_path)
    _record(env, 'lane-0263-plain', '0.25')
    _record(env, 'lane-0263-est', '0.50', estimated=True)
    done = _credits(['status', '--json'], env)
    assert done.returncode == 0, (done.stdout, done.stderr)
    status = json.loads(done.stdout)

    estimated = _numbers(status, lambda k: 'estimated' in k)
    # Plan D2: for the month and for each pull request.
    hits = [v for v in estimated if abs(v - 0.5) < 1e-6 or abs(v - 2 / 3) < 1e-3]
    assert len(hits) >= 2, estimated

    # An estimated dollar is a dollar: the month spend includes it.
    spent = _numbers(status, lambda k: 'estimated' not in k)
    assert _near(spent, 0.75), spent

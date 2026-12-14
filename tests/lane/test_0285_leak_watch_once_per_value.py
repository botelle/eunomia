'''Plan 0285: fleet-leak-watch pages a value once, at its real line.

Blackbox: each test runs bin/fleet-leak-watch as a process over transcripts it
writes under a throwaway HOME. EUNOMIA_FLEET_DIR, FLEET_REVIEWER_TRANSCRIPTS and
FLEET_REVIEWER_GUARD_LOG point at empty temp paths, and no push channel is set.
The tests read only what the tool writes: its exit code, stdout, its state file
and the shared page log. Every credential-shaped value is built at run time.
'''
import base64
import hashlib
import json
import os
import random
import re
import string
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / 'bin' / 'fleet-leak-watch'
TITLE = 'fleet-leak-watch: secret shape'
RNG = random.SystemRandom()
ALNUM = string.ascii_letters + string.digits
UPPER_DIGITS = string.ascii_uppercase + string.digits
HEX = '0123456789abcdef'
B64URL = ALNUM + '-_'
BAD = '@@BAD@@'
LINE_PATTERNS = (re.compile(r'\bline\D{0,3}(\d+)', re.I), re.compile(r'\.jsonl[:#](\d+)\b'))


def _rand(alphabet, n):
    return ''.join(RNG.choice(alphabet) for _ in range(n))


def cloud_key():
    return 'AK' + 'IA' + _rand(UPPER_DIGITS, 16)


def two_rule_key():
    # The hosttools shape: one `sk-a` value both openai-key and anthropic-key match.
    return 's' + 'k-ant-api03-' + _rand(ALNUM, 40)


def forge_hex():
    return _rand(HEX, 40)


def assignment_value():
    return _rand(ALNUM, 32)


def _b64(obj):
    raw = json.dumps(obj, separators=(',', ':')).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip('=')


def jwt_head_payload():
    return _b64({'alg': 'HS256', 'typ': 'JWT'}) + '.' + _b64({'sub': _rand(ALNUM, 12)})


def jwt_sig():
    return _rand(B64URL, 43)


def pem_header():
    return '-----' + 'BEGIN RSA ' + 'PRIVATE KEY' + '-----'


def key_of(value):
    return 'v:' + hashlib.sha256(value.encode()).hexdigest()[:16]


def rec(text, bad=b''):
    '''One transcript record ending in a newline, as bytes; BAD in text becomes `bad`.'''
    record = {
        'type': 'user',
        'uuid': _rand(ALNUM, 32),
        'message': {'role': 'user', 'content': [{
            'type': 'tool_result',
            'tool_use_id': 'toolu_' + _rand(ALNUM, 20),
            'content': text,
        }]},
    }
    raw = (json.dumps(record, ensure_ascii=False) + '\n').encode('utf-8')
    return raw.replace(BAD.encode(), bad)


def _strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _strings(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _strings(v)


def lines_named(row):
    found = {row['line']} if isinstance(row.get('line'), int) else set()
    for text in _strings(row):
        for pattern in LINE_PATTERNS:
            found.update(int(m) for m in pattern.findall(text))
    return found


class Fleet:
    def __init__(self, tmp):
        self.tmp = tmp
        self.home = tmp / 'home'
        self.fleet = tmp / 'fleet'
        self.projects = self.home / '.claude' / 'projects' / '-tmp-lane-0285'
        self.reviewer = tmp / 'reviewer-transcripts'
        self.guard_log = tmp / 'reviewer-guard.log'
        for d in (self.projects, self.fleet, self.reviewer):
            d.mkdir(parents=True, exist_ok=True)
        self.guard_log.write_text('')

    def env(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith(('FLEET_', 'EUNOMIA_'))}
        env.update(HOME=str(self.home), EUNOMIA_FLEET_DIR=str(self.fleet),
                   FLEET_REVIEWER_TRANSCRIPTS=str(self.reviewer),
                   FLEET_REVIEWER_GUARD_LOG=str(self.guard_log), TMPDIR=str(self.tmp))
        return env

    def transcript(self, name):
        return self.projects / (name + '.jsonl')

    def run(self, *flags):
        return subprocess.run([sys.executable, str(TOOL), *flags], env=self.env(),
                              cwd=str(self.tmp), capture_output=True, text=True, timeout=120)

    def scan(self, *flags):
        proc = self.run(*flags)
        assert proc.returncode == 0, 'exit %d; stderr: %s' % (proc.returncode, proc.stderr)
        return proc

    def learn(self, name):
        '''Scan a benign transcript once, so the state file and its key for it exist.'''
        path = self.transcript(name)
        path.write_bytes(rec('nothing to see here'))
        self.scan()
        return path

    def _logs(self):
        return [p for base in (self.fleet, self.home) for p in sorted(base.rglob('pages.jsonl'))]

    def page_log_text(self):
        return ''.join(p.read_text(errors='replace') for p in self._logs())

    def pages(self):
        rows = []
        for raw in self.page_log_text().split('\n'):
            if not raw.strip():
                continue
            row = json.loads(raw)
            if isinstance(row, dict) and (row.get('title') == TITLE or TITLE in json.dumps(row)):
                rows.append(row)
        return rows

    def state_path(self):
        found = [p for base in (self.fleet, self.home) for p in base.rglob('*.json')
                 if 'leak-watch' in p.name]
        assert found, 'no leak-watch state file under EUNOMIA_FLEET_DIR or HOME'
        found.sort(key=lambda p: ('state' not in p.name, len(str(p))))
        return found[0]

    def state(self):
        return json.loads(self.state_path().read_text())

    def rel_of(self, path):
        offsets = self.state().get('offsets', {})
        hits = [k for k in offsets if str(path).endswith(k) or k.endswith(path.name)]
        assert len(hits) == 1, 'no single offsets key for %s in %r' % (path.name, sorted(offsets))
        return hits[0]

    def make_legacy(self, path, offset):
        '''Rewrite the state as a pre-0285 run left it: no lines map, this offset.'''
        sp = self.state_path()
        state = json.loads(sp.read_text())
        rel = self.rel_of(path)
        state.pop('lines', None)
        state['offsets'] = {rel: offset}
        sp.write_text(json.dumps(state))
        return rel


def assert_pages(fleet, count, line=None):
    rows = fleet.pages()
    assert len(rows) == count, 'expected %d secret-shape page(s), got %d: %r' % (count, len(rows), rows)
    if line is not None:
        for row in rows:
            assert line in lines_named(row), 'page does not name line %d: %r' % (line, row)
    return rows


@pytest.fixture
def fleet(tmp_path):
    return Fleet(tmp_path)


def test_exit_codes_and_dry_run_writes_no_state(fleet):
    fleet.transcript('s0').write_bytes(rec('ok ' + cloud_key()))
    assert fleet.run('--no-such-flag').returncode == 2
    assert fleet.run('--dry-run').returncode == 0
    assert not [p for base in (fleet.fleet, fleet.home) for p in base.rglob('*.json')
                if 'leak-watch' in p.name]
    fleet.scan()


def test_one_value_in_three_transcripts_pages_once(fleet):
    value = cloud_key()
    for n in range(3):
        fleet.transcript('s%d' % n).write_bytes(rec('aws configure list ' + value))
    fleet.scan()
    assert_pages(fleet, 1)
    fleet.transcript('s3').write_bytes(rec('again ' + value))
    fleet.scan()
    assert_pages(fleet, 1)
    assert key_of(value) in json.dumps(fleet.state())


def test_one_value_two_rules_pages_once_naming_both(fleet):
    value = two_rule_key()
    fleet.transcript('s0').write_bytes(rec('env: ' + value))
    fleet.transcript('s1').write_bytes(rec('env: ' + value))
    fleet.scan()
    text = json.dumps(assert_pages(fleet, 1)[0])
    assert 'anthropic-key' in text
    assert 'openai-key' in text


def test_jwt_value_is_the_whole_token(tmp_path):
    head_payload = jwt_head_payload()
    differ = Fleet(tmp_path / 'differ')
    differ.transcript('s0').write_bytes(rec('bearer ' + head_payload + '.' + jwt_sig()))
    differ.transcript('s1').write_bytes(rec('bearer ' + head_payload + '.' + jwt_sig()))
    differ.scan()
    assert_pages(differ, 2)

    token = jwt_head_payload() + '.' + jwt_sig()
    same = Fleet(tmp_path / 'same')
    same.transcript('s0').write_bytes(rec('bearer ' + token))
    same.transcript('s1').write_bytes(rec('bearer ' + token + '. done'))
    same.scan()
    assert_pages(same, 1)
    assert key_of(token) in json.dumps(same.state())


def test_context_rules_hash_the_credential_not_its_wrapper(tmp_path):
    hexv = forge_hex()
    forge = Fleet(tmp_path / 'forge')
    forge.transcript('s0').write_bytes(rec('git remote: token=' + hexv))
    forge.transcript('s1').write_bytes(rec('curl -H "Authorization: token ' + hexv + '" /api'))
    forge.scan()
    assert_pages(forge, 1)
    assert key_of(hexv) in json.dumps(forge.state())

    value = assignment_value()
    para = Fleet(tmp_path / 'paranoid')
    para.transcript('s0').write_bytes(rec('password=' + value))
    para.transcript('s1').write_bytes(rec('password: "' + value + '",'))
    para.transcript('s2').write_bytes(rec('ANGELIA_TOKEN=' + value))
    para.scan('--paranoid')
    assert_pages(para, 1)
    assert key_of(value) in json.dumps(para.state())


def test_private_key_still_pages_once_per_transcript(fleet):
    for n in range(2):
        fleet.transcript('s%d' % n).write_bytes(rec(pem_header() + '\n' + _rand(ALNUM, 64)))
    fleet.scan()
    assert_pages(fleet, 2)
    fleet.scan()
    assert_pages(fleet, 2)
    # Plan 0311: with no page channel (this fixture sets none) an undelivered
    # page is kept in `pending` for a later run, not marked `alerted`.
    st = fleet.state()
    keys = [k for k in list(st.get('alerted', [])) + list(st.get('pending', {}))
            if ':private-key:' in k]
    assert len(keys) == 2
    assert not [k for k in keys if k.startswith('v:')]


def test_chunk_is_cut_in_raw_bytes_after_invalid_utf8(fleet):
    value = cloud_key()
    path = fleet.transcript('s0')
    first = rec('bytes ' + BAD + ' here', bad=b'\xff')
    second = rec('key ' + value + ' tail of the record')
    cut = second.index(value.encode()) + len(value) + 4
    path.write_bytes(first + second[:cut])
    fleet.scan()
    assert fleet.state()['offsets'][fleet.rel_of(path)] == len(first)
    assert_pages(fleet, 0)
    with path.open('ab') as fh:
        fh.write(second[cut:])
    fleet.scan()
    assert_pages(fleet, 1, line=2)


def test_legacy_offset_inside_a_record_rewinds_to_its_start(fleet):
    path = fleet.learn('s0')
    first = rec('plain output')
    path.write_bytes(first + rec('found ' + cloud_key()))
    fleet.make_legacy(path, len(first) + 2)
    fleet.scan()
    assert_pages(fleet, 1, line=2)


def test_legacy_cursor_over_advanced_onto_a_newline(fleet):
    path = fleet.learn('s0')
    value = cloud_key()
    second = rec('found ' + value)
    if len(second) % 2:
        second = rec('found ' + value + ' ')
    n = len(second) // 2
    first = rec('x' + BAD + 'y', bad=b'\xffa' * n)
    path.write_bytes(first + second)
    fleet.make_legacy(path, len(first) + 2 * n)
    fleet.scan()
    assert_pages(fleet, 1, line=2)


def test_legacy_offset_past_eof(fleet):
    path = fleet.learn('s0')
    first = rec('short now')
    path.write_bytes(first)
    fleet.make_legacy(path, len(first) + 4096)
    fleet.scan()
    assert_pages(fleet, 0)
    with path.open('ab') as fh:
        fh.write(rec('later ' + cloud_key()))
    fleet.scan()
    assert_pages(fleet, 1, line=2)


def test_second_scan_reports_absolute_one_based_line(fleet):
    path = fleet.transcript('s0')
    path.write_bytes(b''.join(rec('row %d' % n) for n in range(3)))
    fleet.scan()
    with path.open('ab') as fh:
        fh.write(rec('row 3') + rec('row 4') + rec('found ' + cloud_key()))
    fleet.scan()
    assert_pages(fleet, 1, line=6)
    state = fleet.state()
    rel = fleet.rel_of(path)
    assert isinstance(state['offsets'][rel], int)
    assert state['offsets'][rel] == path.stat().st_size
    assert state['lines'][rel] == 6


@pytest.mark.parametrize('sep', [0x2028, 0x2029, 0x85])
def test_raw_line_separators_inside_json_strings(tmp_path, sep):
    ch = chr(sep)
    before = Fleet(tmp_path / 'before')
    before.transcript('s0').write_bytes(rec('a' + ch + 'b' + ch + 'c') + rec('found ' + cloud_key()))
    before.scan()
    assert_pages(before, 1, line=2)

    inside = Fleet(tmp_path / 'inside')
    inside.transcript('s0').write_bytes(rec('a' + ch + 'b ' + cloud_key()))
    inside.scan()
    assert_pages(inside, 1, line=1)


def test_legacy_state_without_line_count(fleet):
    path = fleet.learn('s0')
    body = b''.join(rec('row %d' % n) for n in range(3))
    path.write_bytes(body)
    fleet.make_legacy(path, len(body))
    with path.open('ab') as fh:
        fh.write(rec('found ' + cloud_key()))
    fleet.scan()
    assert_pages(fleet, 1, line=4)
    assert fleet.state()['lines'][fleet.rel_of(path)] == 4


def test_legacy_cursor_past_a_record_the_old_scanner_skipped(fleet):
    path = fleet.learn('s0')
    body = (rec('earlier ' + cloud_key())
            + rec('x' + chr(0x2028) + 'y ' + cloud_key())
            + rec('after'))
    path.write_bytes(body)
    fleet.make_legacy(path, len(body))
    fleet.scan()
    # One page, at line 2: the record without U+2028 at line 1 is not re-read.
    assert_pages(fleet, 1, line=2)
    fleet.scan()
    assert_pages(fleet, 1)


def test_no_row_or_state_key_carries_the_value(fleet):
    values = [cloud_key(), forge_hex(), jwt_head_payload() + '.' + jwt_sig()]
    fleet.transcript('s0').write_bytes(
        rec('a ' + values[0]) + rec('token=' + values[1]) + rec('b ' + values[2]))
    proc = fleet.scan()
    assert_pages(fleet, 3)
    log = fleet.page_log_text()
    state_text = fleet.state_path().read_text()
    for value in values:
        full = hashlib.sha256(value.encode()).hexdigest()
        assert value not in log
        assert value not in state_text
        assert value not in proc.stdout and value not in proc.stderr
        assert full[:16] not in log
        assert key_of(value) not in log
        assert key_of(value) in state_text

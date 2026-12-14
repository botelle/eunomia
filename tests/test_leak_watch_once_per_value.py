#!/usr/bin/env python3
"""Plan 0285: leak-watch pages a value once, at its real 1-based line."""
import hashlib
import importlib.machinery
import importlib.util
import json
import random
import string
from pathlib import Path

import pytest

BIN = Path(__file__).resolve().parent.parent / "bin"
_ALNUM = string.ascii_letters + string.digits


def _rand(alphabet, n, seed):
    rng = random.Random(seed)
    while True:
        s = "".join(rng.choice(alphabet) for _ in range(n))
        if any(c.isdigit() for c in s) and any(c.isalpha() for c in s):
            return s


def _sk(seed=1):
    return "sk-" + _rand(_ALNUM, 36, seed)


def _hex(seed=2):
    return _rand("0123456789abcdef", 40, seed)


def _jwt(sig_seed, head_seed=3):
    return "eyJ" + _rand(_ALNUM, 20, head_seed) + "." + _rand(_ALNUM, 20, 4) + "." + _rand(_ALNUM, 20, sig_seed)


def _rec(text):
    return json.dumps({"type": "user", "message": {"content": [
        {"type": "tool_result", "content": text}]}}, ensure_ascii=False)


class Env:
    def __init__(self, tmp_path, monkeypatch):
        loader = importlib.machinery.SourceFileLoader("lw285", str(BIN / "fleet-leak-watch"))
        self.mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("lw285", loader))
        loader.exec_module(self.mod)
        self.projects = tmp_path / "projects" / "-Users-x"
        self.projects.mkdir(parents=True)
        self.fleet = tmp_path / "fleet"
        self.fleet.mkdir()
        monkeypatch.setattr(self.mod, "PROJECTS", tmp_path / "projects")
        monkeypatch.setenv("EUNOMIA_FLEET_DIR", str(self.fleet))
        monkeypatch.setenv("FLEET_REVIEWER_TRANSCRIPTS", str(tmp_path / "none"))
        monkeypatch.setenv("FLEET_REVIEWER_GUARD_LOG", str(tmp_path / "noguard"))
        self.alerts = []
        monkeypatch.setattr(self.mod, "_alert", lambda rel, ln, f: self.alerts.append((rel, ln, f)))
        monkeypatch.setattr(self.mod, "_record_page", lambda *a, **k: None)

    def write(self, name, *records, raw=None):
        data = raw if raw is not None else ("\n".join(records) + "\n").encode()
        (self.projects / name).write_bytes(data)

    def run(self, *argv):
        self.alerts.clear()
        self.mod.main(list(argv))
        return list(self.alerts)

    @property
    def state_path(self):
        return self.fleet / "leak-watch.state.json"

    def state(self):
        return json.loads(self.state_path.read_text())

    def set_state(self, **kw):
        st = {"offsets": {}, "alerted": []}
        st.update(kw)
        self.state_path.write_text(json.dumps(st))


@pytest.fixture
def env(tmp_path, monkeypatch):
    return Env(tmp_path, monkeypatch)


REL = "-Users-x/s.jsonl"


def test_one_value_in_three_transcripts_pages_once(env):
    v = _sk()
    for n in "abc":
        env.write(f"{n}.jsonl", _rec(f"out {v}"))
    assert len(env.run()) == 1
    assert env.run() == []


def test_one_value_two_rules_one_page_naming_both(env):
    v = "sk-ant-api03-" + _rand(_ALNUM, 40, 5)
    env.write("a.jsonl", _rec(v))
    (_, _, f), = env.run()
    assert set(f.split(", ")) == {"openai-key", "anthropic-key"}


def test_jwt_signature_is_part_of_the_value(env):
    env.write("a.jsonl", _rec(f"x {_jwt(10)}"))
    env.write("b.jsonl", _rec(f"x {_jwt(11)}"))
    assert len(env.run()) == 2


def test_same_jwt_with_different_neighbours_pages_once(env):
    j = _jwt(10)
    env.write("a.jsonl", _rec(f'"{j}"'))
    env.write("b.jsonl", _rec(f"see {j}. next"))
    assert len(env.run()) == 1


def test_context_rules_hash_the_credential(env):
    v = _hex()
    env.write("a.jsonl", _rec(f"token={v}"))
    env.write("b.jsonl", _rec(f"Authorization: token {v}"))
    assert len(env.run()) == 1


def test_paranoid_assignment_forms_share_a_value(env):
    v = _rand(_ALNUM, 30, 7)
    env.write("a.jsonl", _rec(f"password={v}"))
    env.write("b.jsonl", _rec(f'password: "{v}",'))
    env.write("c.jsonl", _rec(f"ANGELIA_TOKEN={v}"))
    assert len(env.run("--paranoid")) == 1


def test_private_key_keeps_per_transcript_key(env):
    hdr = "-----BEGIN OPENSSH PRIVATE KEY-----"
    env.write("a.jsonl", _rec(hdr))
    env.write("b.jsonl", _rec(hdr))
    assert len(env.run()) == 2
    assert env.run() == []
    assert any(k.startswith("-Users-x/a.jsonl:private-key:") for k in env.state()["alerted"])


def test_invalid_byte_line_then_partial_record(env):
    v = _sk()
    first = _rec("nothing").encode() + b"\xff\n"
    partial = _rec(f"out {v}").encode()
    env.write("s.jsonl", raw=first + partial[:-5])
    assert env.run() == []
    assert env.state()["offsets"][REL] == len(first)
    env.write("s.jsonl", raw=first + partial + b"\n")
    (_, ln, _), = env.run()
    assert ln == 2


def test_legacy_offset_inside_a_record(env):
    v = _sk()
    r1, r2 = _rec("hello"), _rec(f"out {v}")
    env.write("s.jsonl", r1, r2)
    env.set_state(offsets={REL: len(r1) + 1 + 2})
    (_, ln, _), = env.run()
    assert ln == 2


def test_legacy_cursor_overshot_onto_a_newline(env):
    """N isolated invalid bytes, then a credential record of exactly 2N bytes
    with its newline; the old scanner saved the end of that record."""
    v = _sk()
    n = 70
    body = (b'{"x":"' + b"\xffa" * n + b'"}\n')
    assert body.count(b"\xff") == n
    base = _rec(v)
    pad = 2 * n - len(base.encode()) - 1
    assert pad >= 0
    second = _rec(v + " " * pad).encode() + b"\n"
    assert len(second) == 2 * n
    data = body + second
    env.write("s.jsonl", raw=data)
    env.set_state(offsets={REL: len(data)})
    (_, ln, _), = env.run()
    assert ln == 2
    assert env.run() == []


def test_legacy_offset_past_end_of_file(env):
    v = _sk()
    env.write("s.jsonl", _rec("a"), _rec(f"b {v}"))
    env.set_state(offsets={REL: 10 ** 6})
    assert env.run() == []
    assert env.state()["offsets"][REL] <= (env.projects / "s.jsonl").stat().st_size
    with (env.projects / "s.jsonl").open("a") as fh:
        fh.write(_rec(f"c {_sk(9)}") + "\n")
    (_, ln, _), = env.run()
    assert ln == 3


def test_second_scan_of_appended_file_reports_absolute_line(env):
    env.write("s.jsonl", _rec("a"), _rec("b"))
    assert env.run() == []
    with (env.projects / "s.jsonl").open("a") as fh:
        fh.write(_rec("c") + "\n" + _rec(f"d {_sk()}") + "\n")
    (_, ln, _), = env.run()
    assert ln == 4
    assert env.state()["lines"][REL] == 4


def test_u2028_does_not_shift_lines_or_hide_the_record(env):
    v1, v2 = _sk(1), _sk(2)
    env.write("s.jsonl", _rec("a b"), _rec(f"k {v1}  {v2}"))
    (_, ln, _), = env.run()
    assert ln == 2


def test_legacy_state_without_line_count_reports_line(env):
    v = _sk()
    r1, r2 = _rec("a"), _rec("b")
    env.write("s.jsonl", r1, r2, _rec(f"c {v}"))
    env.set_state(offsets={REL: len(r1) + len(r2) + 2})
    (_, ln, _), = env.run()
    assert ln == 3


def test_legacy_cursor_past_a_skipped_u2028_record(env):
    v = _sk()
    plain = _rec(f"plain {_sk(8)}")
    skipped = _rec(f"a  {v}")
    data = (plain + "\n" + skipped + "\n").encode()
    env.write("s.jsonl", plain, skipped)
    env.set_state(offsets={REL: len(data)})
    (_, ln, _), = env.run()
    assert ln == 2, "only the record the old scanner skipped is re-read"
    assert env.run() == []


def test_no_row_or_state_holds_the_value_or_its_hash(env, monkeypatch):
    v = _sk()
    h = hashlib.sha256(v.encode()).hexdigest()[:16]
    rows = []
    # the real _alert, with only the sender stubbed: what it hands _notify is
    # what gets written to pages.jsonl
    monkeypatch.undo()
    monkeypatch.setattr(env.mod, "PROJECTS", env.projects.parent)
    monkeypatch.setenv("EUNOMIA_FLEET_DIR", str(env.fleet))
    monkeypatch.setenv("FLEET_REVIEWER_TRANSCRIPTS", str(env.fleet / "none"))
    monkeypatch.setenv("FLEET_REVIEWER_GUARD_LOG", str(env.fleet / "noguard"))
    monkeypatch.setattr(env.mod, "_notify",
                        lambda title, msg, body: rows.append((title, msg, body)) or True)
    env.write("s.jsonl", _rec(f"x {v}"))
    env.mod.main([])
    assert len(rows) == 1
    blob = json.dumps(rows)
    assert v not in blob and h not in blob and "v:" not in blob
    assert "line 1" in rows[0][1]
    st = env.state_path.read_text()
    assert v not in st
    assert f"v:{h}" in st

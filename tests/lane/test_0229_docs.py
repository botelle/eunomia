'''Plan 0229 D4: the documents the plan names describe its new behaviour.

Blackbox: these read the repository's own documents, which are the output
D4 states in words. No source file is read.
'''
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / 'docs'
DB_DIR = DOCS / 'declared-behaviour'
DB_FILE = DOCS / 'declared-behaviour.md'


def _read(path):
    assert path.is_file(), '%s is missing' % path
    return path.read_text(encoding='utf-8')


def _section(text, predicate):
    out, level = [], None
    for line in text.splitlines():
        hashes = len(line) - len(line.lstrip('#'))
        is_heading = hashes > 0 and line[hashes:hashes + 1] == ' '
        if is_heading:
            title = line[hashes:].strip()
            if level is None and predicate(title):
                level = hashes
                out.append(line)
                continue
            if level is not None and hashes <= level:
                break
        if level is not None:
            out.append(line)
    return '\n'.join(out) if level is not None else None


def _program_entry(prog):
    if DB_DIR.is_dir():
        return _read(DB_DIR / (prog + '.md'))
    entry = _section(_read(DB_FILE), lambda t: t == 'bin/' + prog)
    assert entry is not None, 'no entry for bin/%s in %s' % (prog, DB_FILE)
    return entry


@pytest.mark.covers('D4')
def test_exactly_one_declared_behaviour_layout_exists():
    # Plan 0229 D4: never create the layout that is not on main; 0221's
    # reader reports a gap when both exist.
    assert DB_DIR.is_dir() != DB_FILE.is_file(), (
        'expected exactly one of %s and %s' % (DB_DIR, DB_FILE))


@pytest.mark.covers('D4')
def test_declared_fleet_merge_names_the_prefix_drop_log_line():
    assert 'dropped WIP prefix' in _program_entry('fleet-merge')


@pytest.mark.covers('D4')
def test_declared_fleet_merge_names_the_lane_closed_issue():
    assert 'Lane-closed-for' in _program_entry('fleet-merge')


@pytest.mark.covers('D4')
def test_declared_fleet_merge_names_the_close_markers():
    assert 'lane-closed-unlanded' in _program_entry('fleet-merge')


@pytest.mark.covers('D4')
def test_declared_fleet_triage_names_the_undetermined_issue():
    assert 'Lane-undetermined-for' in _program_entry('fleet-triage')


@pytest.mark.covers('D4')
def test_declared_fleet_triage_names_the_second_attempt():
    assert 'attempts' in _program_entry('fleet-triage')


@pytest.mark.covers('D4')
def test_fleet_merge_doc_has_closing_a_lane_subsection():
    section = _section(_read(DOCS / 'fleet-merge.md'), lambda t: 'Closing a lane' in t)
    assert section is not None, 'no "Closing a lane" heading in docs/fleet-merge.md'
    assert 'Lane-closed-for' in section


@pytest.mark.covers('D4')
def test_fleet_merge_doc_tests_pr_section_states_t2_and_prefix():
    section = _section(_read(DOCS / 'fleet-merge.md'), lambda t: 'A `tests` PR' in t)
    assert section is not None, 'no "A `tests` PR" heading in docs/fleet-merge.md'
    assert 'abandoned' in section
    assert 'WIP' in section


@pytest.mark.covers('D4')
def test_meeting_triage_doc_names_the_undetermined_issue():
    assert 'Lane-undetermined-for' in _read(DOCS / 'meeting-triage.md')


@pytest.mark.covers('D4')
def test_test_lane_doc_landing_section_says_fleet_merge_removes_wip():
    section = _section(_read(DOCS / 'test-lane.md'), lambda t: 'The landing pull request' in t)
    assert section is not None, 'no "The landing pull request" heading in docs/test-lane.md'
    assert 'WIP' in section
    assert 'fleet-merge' in section

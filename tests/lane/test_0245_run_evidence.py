"""Plan 0245, blackbox: a red test run prints its seed and, for each worker
with a failure, the tests that worker ran up to its last failure; a test that
leaves the working directory changed is put back and fails.

Each case builds a small suite in tmp_path beside a copy of the repository's
tests/conftest.py and runs a real pytest over it as a subprocess, the way
tests/test_env_isolation.py does. No case depends on timing or threads.
"""

import importlib.util
import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CONFTEST = ROOT / "tests" / "conftest.py"

needs_xdist = pytest.mark.skipif(
    importlib.util.find_spec("xdist") is None,
    reason="pytest-xdist is not installed")
needs_randomly = pytest.mark.skipif(
    importlib.util.find_spec("pytest_randomly") is None,
    reason="pytest-randomly is not installed")

# Ground truth: every generated test writes "<worker> <node id>" at setup.
RECORD = '''import os

import pytest

TRUTH = %r


@pytest.fixture(autouse=True)
def _record_order(request):
    worker = os.environ.get("PYTEST_XDIST_WORKER", "main")
    with open(TRUTH, "a") as f:
        print(worker, request.node.nodeid, file=f)
    yield

'''

PHASES = '''
@pytest.fixture
def broken_setup():
    raise RuntimeError("setup boom")


@pytest.fixture
def broken_teardown():
    yield
    raise RuntimeError("teardown boom")


def test_1_passes():
    pass


def test_2_setup_fails(broken_setup):
    pass


def test_3_passes():
    pass


def test_4_teardown_fails(broken_teardown):
    pass


def test_5_passes():
    pass
'''

NESTED = '''import subprocess
import sys

INNER = %r
LOG = %r


def test_runs_nested_pytest():
    with open(LOG, "w") as log:
        rc = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "-p", "no:randomly"],
            cwd=INNER, stdout=log, stderr=subprocess.STDOUT).returncode
    assert rc == 1


def test_outer_fails():
    assert False, 'outer planned failure'
'''

REPLAY = '''LEFT_BEHIND = None


def test_a_sets_a_global():
    global LEFT_BEHIND
    LEFT_BEHIND = "set by test_a"


def test_b_needs_it_unset():
    assert LEFT_BEHIND is None, 'a module global was left behind'
'''

CHDIR = '''import os

AWAY = %r
SEEN = %r


def test_1_chdir_away():
    os.chdir(AWAY)


def test_2_where_am_i():
    with open(SEEN, "w") as f:
        f.write(os.getcwd())
'''

MONKEYPATCHED = '''import os

SEEN = %r


def test_1_monkeypatch_chdir(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)


def test_2_where_am_i():
    with open(SEEN, "w") as f:
        f.write(os.getcwd())
'''


def module(truth, body):
    return RECORD % str(truth) + textwrap.dedent(body)


def ten_tests(failing=None):
    return "".join(
        "\ndef test_t%02d():\n    assert %r, 'planned failure'\n" % (n, n != failing)
        for n in range(10))


def make_suite(where, files, conftest=True):
    where.mkdir(parents=True)
    (where / "pytest.ini").write_text("[pytest]\naddopts =\n")
    if conftest:
        shutil.copy(CONFTEST, where / "conftest.py")
    for name, text in files.items():
        (where / name).write_text(text)
    return where


def run_pytest(where, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTEST_")}
    env.update(PY_COLORS="0", COLUMNS="200")
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", *args],
        cwd=where, env=env, capture_output=True, text=True, timeout=600)


def stripped(text):
    return [line.strip() for line in text.splitlines()]


def truth_lines(path):
    return [tuple(line.split(" ", 1)) for line in path.read_text().splitlines()]


def expected_order(truth, worker, failed):
    order = [node for w, node in truth if w == worker]
    last = max(i for i, node in enumerate(order) if node in failed)
    return [("FAILED " + node) if node in failed else node for node in order[:last + 1]]


def order_sections(text):
    """{worker: [entry, ...]} for every "ORDER <worker>" section in text."""
    sections = {}
    current = None
    for raw in text.splitlines():
        words = raw.strip().strip("=").split()
        if len(words) == 2 and words[0] == "ORDER":
            current = words[1]
            assert current not in sections, "two ORDER sections for " + current
            sections[current] = []
        elif current is None:
            continue
        elif len(words) == 1 and "::" in words[0]:
            sections[current].append(words[0])
        elif len(words) == 2 and words[0] == "FAILED" and "::" in words[1]:
            sections[current].append("FAILED " + words[1])
        elif not words and not sections[current]:
            continue
        else:
            current = None
    return sections


def names_path(text, path):
    """True if path appears in text whole, not as the prefix of a longer path."""
    start = text.find(path)
    while start >= 0:
        after = text[start + len(path):start + len(path) + 1]
        if after != "/" and not (after.isalnum() or after in ("_", "-")):
            return True
        start = text.find(path, start + 1)
    return False


def doc_section(text, title):
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if line.startswith("#") and title in line:
            level = len(line) - len(line.lstrip("#"))
            body, fenced = [], False
            for later in lines[i + 1:]:
                if later.lstrip().startswith("```"):
                    fenced = not fenced
                elif (not fenced and later.startswith("#")
                      and len(later) - len(later.lstrip("#")) <= level):
                    break
                body.append(later)
            return "\n".join(body)
    return None


@needs_xdist
@needs_randomly
@pytest.mark.covers("D1", "D2")
def test_a_red_xdist_run_prints_its_seed_and_only_the_failing_workers_order(tmp_path):
    truth = tmp_path / "truth.txt"
    suite = make_suite(tmp_path / "suite", {"test_suite.py": module(truth, ten_tests(5))})
    proc = run_pytest(suite, "-n", "2", "-p", "randomly", "--randomly-seed=1234")
    out = proc.stdout + proc.stderr
    assert proc.returncode == 1, out
    assert "RANDOMLY_SEED=1234" in stripped(proc.stdout), out
    failed = "test_suite.py::test_t05"
    lines = truth_lines(truth)
    worker = next(w for w, node in lines if node == failed)
    assert order_sections(proc.stdout) == {
        worker: expected_order(lines, worker, {failed})}, out


@needs_xdist
@needs_randomly
@pytest.mark.covers("D1", "D2")
def test_a_green_xdist_run_prints_its_seed_and_no_order(tmp_path):
    truth = tmp_path / "truth.txt"
    suite = make_suite(tmp_path / "suite", {"test_suite.py": module(truth, ten_tests())})
    proc = run_pytest(suite, "-n", "2", "-p", "randomly", "--randomly-seed=1234")
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out
    assert "RANDOMLY_SEED=1234" in stripped(proc.stdout), out
    assert order_sections(proc.stdout) == {}, out


@pytest.mark.covers("D1")
def test_without_randomly_no_seed_line_is_printed(tmp_path):
    truth = tmp_path / "truth.txt"
    suite = make_suite(tmp_path / "suite", {"test_suite.py": module(truth, ten_tests(5))})
    proc = run_pytest(suite, "-p", "no:randomly")
    out = proc.stdout + proc.stderr
    assert proc.returncode == 1, out
    assert "RANDOMLY_SEED=" not in out, out


@pytest.mark.covers("D2")
def test_without_xdist_the_section_is_order_main(tmp_path):
    truth = tmp_path / "truth.txt"
    suite = make_suite(tmp_path / "suite", {"test_suite.py": module(truth, ten_tests(5))})
    proc = run_pytest(suite, "-p", "no:randomly")
    out = proc.stdout + proc.stderr
    assert proc.returncode == 1, out
    expected = expected_order(truth_lines(truth), "main", {"test_suite.py::test_t05"})
    assert expected[-1] == "FAILED test_suite.py::test_t05"
    assert order_sections(proc.stdout) == {"main": expected}, out


@pytest.mark.covers("D2")
def test_setup_and_teardown_failures_are_marked_failed(tmp_path):
    truth = tmp_path / "truth.txt"
    suite = make_suite(tmp_path / "suite", {"test_phases.py": module(truth, PHASES)})
    proc = run_pytest(suite, "-p", "no:randomly")
    out = proc.stdout + proc.stderr
    assert proc.returncode == 1, out
    expected = [
        "test_phases.py::test_1_passes",
        "FAILED test_phases.py::test_2_setup_fails",
        "test_phases.py::test_3_passes",
        "FAILED test_phases.py::test_4_teardown_fails",
    ]
    assert expected == expected_order(truth_lines(truth), "main", {
        "test_phases.py::test_2_setup_fails", "test_phases.py::test_4_teardown_fails"})
    assert order_sections(proc.stdout) == {"main": expected}, out


@pytest.mark.covers("D2")
def test_collection_errors_are_not_listed(tmp_path):
    truth = tmp_path / "truth.txt"
    suite = make_suite(tmp_path / "suite", {
        "test_a_broken.py": "raise RuntimeError('import boom')\n",
        "test_b_ok.py": module(truth, "def test_pass():\n    pass\n\n\n"
                                      "def test_fail():\n    assert False, 'planned failure'\n"),
    })
    proc = run_pytest(suite, "-p", "no:randomly", "--continue-on-collection-errors")
    out = proc.stdout + proc.stderr
    assert proc.returncode == 1, out
    assert order_sections(proc.stdout) == {
        "main": ["test_b_ok.py::test_pass", "FAILED test_b_ok.py::test_fail"]}, out


@pytest.mark.covers("D2")
def test_a_nested_runs_order_stays_in_its_own_output(tmp_path):
    inner = make_suite(tmp_path / "inner", {
        "test_inner_fail.py": "def test_inner_boom():\n    assert False, 'inner planned failure'\n"})
    log = tmp_path / "nested.log"
    suite = make_suite(tmp_path / "suite", {"test_outer.py": NESTED % (str(inner), str(log))})
    proc = run_pytest(suite, "-p", "no:randomly")
    out = proc.stdout + proc.stderr
    assert proc.returncode == 1, out
    nested = log.read_text()
    assert order_sections(nested) == {
        "main": ["FAILED test_inner_fail.py::test_inner_boom"]}, nested
    assert "test_inner_boom" not in out, out
    assert "test_inner_fail.py" not in out, out
    assert order_sections(proc.stdout) == {"main": [
        "test_outer.py::test_runs_nested_pytest",
        "FAILED test_outer.py::test_outer_fails",
    ]}, out


@pytest.mark.covers("D2")
def test_order_main_replays_the_failure(tmp_path):
    suite = make_suite(tmp_path / "suite", {"test_replay.py": REPLAY})
    first = run_pytest(suite, "-p", "no:randomly")
    assert first.returncode == 1, first.stdout + first.stderr
    sections = order_sections(first.stdout)
    assert sections == {"main": [
        "test_replay.py::test_a_sets_a_global",
        "FAILED test_replay.py::test_b_needs_it_unset",
    ]}, first.stdout
    ids = [entry.split()[-1] for entry in sections["main"]]

    replay = run_pytest(suite, "-p", "no:randomly", *ids)
    assert replay.returncode == 1, replay.stdout + replay.stderr
    assert order_sections(replay.stdout) == sections, replay.stdout

    alone = run_pytest(suite, "-p", "no:randomly", ids[-1])
    assert alone.returncode == 0, alone.stdout + alone.stderr


def chdir_suite(tmp_path, conftest):
    away = tmp_path / "elsewhere"
    away.mkdir()
    seen = tmp_path / "seen.txt"
    suite = make_suite(
        tmp_path / "suite",
        {"test_cwd.py": CHDIR % (os.path.realpath(away), str(seen))},
        conftest=conftest)
    return suite, os.path.realpath(away), seen


@pytest.mark.covers("D3")
def test_a_test_left_in_another_directory_fails_and_is_put_back(tmp_path):
    suite, away, seen = chdir_suite(tmp_path, conftest=True)
    proc = run_pytest(suite, "-p", "no:randomly")
    out = proc.stdout + proc.stderr
    old = os.path.realpath(suite)
    assert proc.returncode != 0, out
    flagged = [line for line in stripped(out) if line.startswith(("FAILED ", "ERROR "))]
    assert any("test_cwd.py::test_1_chdir_away" in line for line in flagged), out
    assert not any("test_cwd.py::test_2_where_am_i" in line for line in flagged), out
    assert names_path(out, away), out
    assert names_path(out, old), out
    assert os.path.realpath(seen.read_text()) == old


@pytest.mark.covers("D3")
def test_monkeypatch_chdir_passes(tmp_path):
    seen = tmp_path / "seen.txt"
    suite = make_suite(tmp_path / "suite", {"test_cwd.py": MONKEYPATCHED % str(seen)})
    proc = run_pytest(suite, "-p", "no:randomly")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert os.path.realpath(seen.read_text()) == os.path.realpath(suite)


@pytest.mark.covers("D3")
def test_control_without_the_conftest_the_next_test_sees_the_changed_directory(tmp_path):
    suite, away, seen = chdir_suite(tmp_path, conftest=False)
    proc = run_pytest(suite, "-p", "no:randomly")
    assert os.path.realpath(seen.read_text()) == away, proc.stdout + proc.stderr


@pytest.mark.covers("D4")
def test_ci_doc_says_what_to_do_when_a_test_run_is_red():
    text = (ROOT / "docs" / "ci.md").read_text(encoding="utf-8")
    section = doc_section(text, "When a test run is red")
    assert section is not None, "docs/ci.md has no 'When a test run is red' heading"
    for needle in ("RANDOMLY_SEED=", "ORDER", "-p no:randomly", "0113"):
        assert needle in section, needle
    assert "module global" in section.lower()


@pytest.mark.covers("D4")
def test_ci_yml_comment_names_the_seed_line():
    text = (ROOT / ".forgejo" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert any(line.startswith("#") and "RANDOMLY_SEED=" in line for line in stripped(text))


def test_the_tests_step_command_is_unchanged():
    for name in ("ci.yml", "plans.yml"):
        lines = stripped((ROOT / ".forgejo" / "workflows" / name).read_text(encoding="utf-8"))
        assert ".venv/bin/python -m pytest -q -rs -n 8" in lines, name
        runs = [line for line in lines if line.startswith(".venv/bin/python -m pytest")]
        assert not any(" -v" in line for line in runs), (name, runs)

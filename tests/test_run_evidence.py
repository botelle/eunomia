"""Plan 0245: a red run prints its seed and each failing worker's order.

Every case runs a real pytest, with a copy of the repository's
`tests/conftest.py`, as a subprocess over a small generated suite — the same
pattern `tests/test_env_isolation.py` uses, and for the same reason: the
question is whether the hooks in `conftest.py` behave correctly from inside a
pytest session, not whether they are merely present. No case depends on
timing or threads.
"""
import os
import re
import subprocess
import sys
from pathlib import Path

CONFTEST = Path(__file__).resolve().parent / "conftest.py"

ORDER_RE = re.compile(r"^ORDER (\S+)$", re.M)
SEED_RE = re.compile(r"^RANDOMLY_SEED=(\d+)$", re.M)
NODE_LINE_RE = re.compile(r"^(?:FAILED )?\S+::\S+$")


def _copy_conftest(directory):
    (directory / "conftest.py").write_text(
        CONFTEST.read_text(encoding="utf-8"), encoding="utf-8")


def _run(directory, *args, extra_env=None):
    env = dict(os.environ)
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", *args],
        cwd=directory, capture_output=True, text=True, env=env,
    )


def _seed(output):
    m = SEED_RE.search(output)
    return m.group(1) if m else None


def _order_sections(output):
    """{worker: [node id lines, 'FAILED ' kept]} for every `ORDER <worker>`
    block in `output`."""
    sections = {}
    lines = output.splitlines()
    i = 0
    while i < len(lines):
        m = ORDER_RE.match(lines[i])
        if not m:
            i += 1
            continue
        worker = m.group(1)
        i += 1
        entries = []
        while i < len(lines) and NODE_LINE_RE.match(lines[i]):
            entries.append(lines[i])
            i += 1
        sections[worker] = entries
    return sections


def _write_probe_suite(directory, ground_truth, n, fail_at):
    """`n` one-test files, each appending `<worker> <node id>` to
    `ground_truth` before asserting. `fail_at` (or None) is the index that
    fails."""
    for i in range(n):
        assertion = "assert False" if i == fail_at else "assert True"
        (directory / f"test_probe_{i}.py").write_text(
            "import os\n\n"
            f"def test_{i}(request):\n"
            "    worker = os.environ.get('PYTEST_XDIST_WORKER', 'main')\n"
            f"    with open({str(ground_truth)!r}, 'a') as fh:\n"
            "        fh.write(f'{worker} {request.node.nodeid}\\n')\n"
            f"    {assertion}\n"
        )


def _ground_truth_by_worker(ground_truth):
    by_worker = {}
    for line in ground_truth.read_text(encoding="utf-8").splitlines():
        worker, nodeid = line.split(" ", 1)
        by_worker.setdefault(worker, []).append(nodeid)
    return by_worker


def test_a_red_xdist_run_prints_the_seed_and_the_failing_workers_order(tmp_path):
    suite = tmp_path / "suite"
    suite.mkdir()
    _copy_conftest(suite)
    ground_truth = tmp_path / "ground_truth.txt"
    n = 6
    fail_at = 3
    _write_probe_suite(suite, ground_truth, n=n, fail_at=fail_at)

    done = _run(suite, "-n", "2", "-p", "randomly", "--randomly-seed=1234",
                "-q", *[f"test_probe_{i}.py" for i in range(n)])
    output = done.stdout + done.stderr

    assert _seed(output) == "1234", output

    by_worker = _ground_truth_by_worker(ground_truth)
    failing_nodeid = f"test_probe_{fail_at}.py::test_{fail_at}"
    fail_worker = next(w for w, ids in by_worker.items() if failing_nodeid in ids)

    expected = list(by_worker[fail_worker])
    idx = expected.index(failing_nodeid)
    expected = expected[:idx] + [f"FAILED {expected[idx]}"]

    sections = _order_sections(output)
    assert sections == {fail_worker: expected}, (output, by_worker, sections)


def test_an_all_passing_xdist_run_prints_the_seed_and_no_order_section(tmp_path):
    suite = tmp_path / "suite"
    suite.mkdir()
    _copy_conftest(suite)
    ground_truth = tmp_path / "ground_truth.txt"
    n = 4
    _write_probe_suite(suite, ground_truth, n=n, fail_at=None)

    done = _run(suite, "-n", "2", "-p", "randomly", "--randomly-seed=1234",
                "-q", *[f"test_probe_{i}.py" for i in range(n)])
    output = done.stdout + done.stderr

    assert done.returncode == 0, output
    assert _seed(output) == "1234", output
    assert _order_sections(output) == {}, output


def test_no_randomly_plugin_means_no_seed_line(tmp_path):
    suite = tmp_path / "suite"
    suite.mkdir()
    _copy_conftest(suite)
    (suite / "test_ok.py").write_text("def test_ok():\n    assert True\n")

    done = _run(suite, "-p", "no:randomly", "-q", "test_ok.py")
    output = done.stdout + done.stderr

    assert done.returncode == 0, output
    assert _seed(output) is None, output


def test_without_xdist_the_section_is_order_main(tmp_path):
    suite = tmp_path / "suite"
    suite.mkdir()
    _copy_conftest(suite)
    ground_truth = tmp_path / "ground_truth.txt"
    n = 3
    _write_probe_suite(suite, ground_truth, n=n, fail_at=1)

    done = _run(suite, "-p", "no:randomly", "-q",
                *[f"test_probe_{i}.py" for i in range(n)])
    output = done.stdout + done.stderr

    sections = _order_sections(output)
    assert list(sections.keys()) == ["main"], output
    assert sections["main"] == [
        "test_probe_0.py::test_0", "FAILED test_probe_1.py::test_1",
    ], output


def test_setup_and_teardown_failures_are_each_marked_failed(tmp_path):
    suite = tmp_path / "suite"
    suite.mkdir()
    _copy_conftest(suite)
    (suite / "test_fixtures.py").write_text(
        "import pytest\n\n"
        "@pytest.fixture\n"
        "def boom_setup():\n"
        "    raise RuntimeError('boom setup')\n\n"
        "@pytest.fixture\n"
        "def boom_teardown():\n"
        "    yield\n"
        "    raise RuntimeError('boom teardown')\n\n"
        "def test_ok():\n"
        "    assert True\n\n"
        "def test_setup_fails(boom_setup):\n"
        "    pass\n\n"
        "def test_between():\n"
        "    assert True\n\n"
        "def test_teardown_fails(boom_teardown):\n"
        "    assert True\n\n"
        "def test_after():\n"
        "    assert True\n"
    )

    done = _run(suite, "-p", "no:randomly", "-q", "test_fixtures.py")
    output = done.stdout + done.stderr

    sections = _order_sections(output)
    assert sections == {"main": [
        "test_fixtures.py::test_ok",
        "FAILED test_fixtures.py::test_setup_fails",
        "test_fixtures.py::test_between",
        "FAILED test_fixtures.py::test_teardown_fails",
    ]}, output


def test_a_nested_pytests_node_ids_do_not_reach_the_outer_order(tmp_path):
    suite = tmp_path / "suite"
    suite.mkdir()
    _copy_conftest(suite)
    (suite / "test_outer.py").write_text(
        "import os, subprocess, sys\n\n"
        "def test_runs_a_nested_pytest(tmp_path):\n"
        "    nested = tmp_path / 'nested'\n"
        "    nested.mkdir()\n"
        "    import shutil\n"
        "    shutil.copy(os.environ['EUNOMIA_CONFTEST_SRC'], nested / 'conftest.py')\n"
        "    (nested / 'test_inner.py').write_text(\n"
        "        'def test_inner_fails():\\n    assert False\\n')\n"
        "    subprocess.run([sys.executable, '-m', 'pytest', '-q',\n"
        "                    '-p', 'no:randomly', 'test_inner.py'],\n"
        "                   cwd=nested, capture_output=True, text=True)\n\n"
        "def test_outer_fails():\n"
        "    assert False\n"
    )

    done = _run(suite, "-p", "no:randomly", "-q", "test_outer.py",
                extra_env={"EUNOMIA_CONFTEST_SRC": str(CONFTEST)})
    output = done.stdout + done.stderr

    assert "test_inner.py" not in output, output
    sections = _order_sections(output)
    assert sections == {"main": [
        "test_outer.py::test_runs_a_nested_pytest",
        "FAILED test_outer.py::test_outer_fails",
    ]}, output


def test_replaying_a_workers_order_reproduces_the_failure(tmp_path):
    suite = tmp_path / "suite"
    suite.mkdir()
    _copy_conftest(suite)
    (suite / "shared_state.py").write_text("FLAG = None\n")
    (suite / "test_a_sets.py").write_text(
        "import shared_state\n\n"
        "def test_sets():\n"
        "    shared_state.FLAG = True\n"
    )
    (suite / "test_b_reads.py").write_text(
        "import shared_state\n\n"
        "def test_reads():\n"
        "    assert shared_state.FLAG is None\n"
    )

    first = _run(suite, "-p", "no:randomly", "-q",
                 "test_a_sets.py", "test_b_reads.py")
    output = first.stdout + first.stderr
    assert first.returncode != 0, output

    sections = _order_sections(output)
    ids = [e.removeprefix("FAILED ") for e in sections["main"]]
    assert ids == ["test_a_sets.py::test_sets", "test_b_reads.py::test_reads"]

    replay = _run(suite, "-p", "no:randomly", "-q", *ids)
    assert replay.returncode != 0, replay.stdout + replay.stderr
    assert "test_b_reads.py::test_reads" in (replay.stdout + replay.stderr)

    alone = _run(suite, "-p", "no:randomly", "-q", "test_b_reads.py")
    assert alone.returncode == 0, alone.stdout + alone.stderr


def test_a_test_that_leaves_the_working_directory_changed_fails_at_teardown(tmp_path):
    suite = tmp_path / "suite"
    suite.mkdir()
    _copy_conftest(suite)
    (suite / "test_chdir.py").write_text(
        "import os\n\n"
        "def test_before():\n"
        "    assert True\n\n"
        "def test_bad_chdir(tmp_path):\n"
        "    os.chdir(str(tmp_path))\n\n"
        "def test_after():\n"
        "    assert os.getcwd() == os.environ['EUNOMIA_EXPECTED_CWD']\n\n"
        "def test_monkeypatch_chdir(tmp_path, monkeypatch):\n"
        "    monkeypatch.chdir(str(tmp_path))\n"
        "    assert os.getcwd() == str(tmp_path)\n"
    )

    done = _run(suite, "-p", "no:randomly", "-q", "test_chdir.py",
                extra_env={"EUNOMIA_EXPECTED_CWD": str(suite)})
    output = done.stdout + done.stderr

    assert "FAILED test_chdir.py::test_bad_chdir" in output, output
    assert "left the working directory changed" in output, output
    assert str(suite) in output, output
    assert "FAILED test_chdir.py::test_after" not in output, output
    assert "FAILED test_chdir.py::test_monkeypatch_chdir" not in output, output


def test_without_the_guard_a_chdir_leak_crosses_into_the_next_test(tmp_path):
    """Prove the alarm: the same suite, with no `conftest.py` present, lets
    the directory change cross into the next test."""
    suite = tmp_path / "suite"
    suite.mkdir()
    (suite / "test_chdir.py").write_text(
        "import os\n\n"
        "def test_before():\n"
        "    assert True\n\n"
        "def test_bad_chdir(tmp_path):\n"
        "    os.chdir(str(tmp_path))\n\n"
        "def test_after():\n"
        "    assert os.getcwd() == os.environ['EUNOMIA_EXPECTED_CWD']\n"
    )

    done = _run(suite, "-p", "no:randomly", "-q", "test_chdir.py",
                extra_env={"EUNOMIA_EXPECTED_CWD": str(suite)})
    output = done.stdout + done.stderr

    assert "FAILED test_chdir.py::test_after" in output, (
        "the control did not fail either, so it proves nothing:\n" + output)

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
FLEET_BUNDLE = REPO_ROOT / "bin" / "fleet-bundle"
DECLARED_FILE = REPO_ROOT / "docs" / "declared-behaviour.md"
DECLARED_DIR = REPO_ROOT / "docs" / "declared-behaviour"


def _run_bundle(repo: Path, *extra_args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(FLEET_BUNDLE), str(repo), *extra_args],
        capture_output=True,
        text=True,
        check=False,
    )


def _bundle_json(repo: Path) -> dict[str, Any]:
    proc = _run_bundle(repo, "--format", "json")
    assert proc.returncode == 0, f"fleet-bundle failed ({proc.returncode}): {proc.stderr}"
    data = json.loads(proc.stdout)
    assert isinstance(data, dict)
    return data


def _doc_gaps(bundle: dict[str, Any]) -> list[dict[str, str]]:
    gaps = bundle.get("gaps", [])
    assert isinstance(gaps, list)
    return [
        g
        for g in gaps
        if isinstance(g, dict) and g.get("target") == "docs/declared-behaviour.md"
    ]


@pytest.mark.covers("D1")
def test_d1_single_file_removed_and_directory_populated() -> None:
    assert not DECLARED_FILE.exists(), "docs/declared-behaviour.md must be deleted"
    assert DECLARED_DIR.is_dir(), "docs/declared-behaviour/ directory must exist"

    readme = DECLARED_DIR / "README.md"
    records = DECLARED_DIR / "records.md"
    assert readme.is_file(), "docs/declared-behaviour/README.md must exist"
    assert records.is_file(), "docs/declared-behaviour/records.md must exist"

    entries = sorted(DECLARED_DIR.iterdir())
    assert all(p.is_file() and p.suffix == ".md" for p in entries), (
        "docs/declared-behaviour/ must hold only .md files"
    )
    program_files = [p for p in entries if p.name not in {"README.md", "records.md"}]
    assert len(program_files) >= 65


@pytest.mark.covers("D1")
def test_d1_readme_has_preamble_and_no_program_headings() -> None:
    readme_text = (DECLARED_DIR / "README.md").read_text(encoding="utf-8")
    lines = readme_text.splitlines()
    assert lines, "README.md must not be empty"
    assert lines[0].startswith("# eunomia"), "README.md must start with the document title"
    assert "## Programs" in lines, "README.md must hold the ## Programs heading"
    assert not any(line.startswith("### ") for line in lines), (
        "README.md must hold no ### heading"
    )
    assert not any(line.startswith("## Records") for line in lines), (
        "README.md must not hold the ## Records section"
    )


@pytest.mark.covers("D1")
def test_d1_records_holds_records_section() -> None:
    records_text = (DECLARED_DIR / "records.md").read_text(encoding="utf-8")
    lines = records_text.splitlines()
    assert lines, "records.md must not be empty"
    assert lines[0] == "## Records", "records.md must start with ## Records"
    headings = [line for line in lines if line.startswith("### ")]
    assert "### Event record" in headings
    assert "### Lease record" in headings
    assert "### Change-request record" in headings
    assert "### Event types" in headings


@pytest.mark.covers("D1")
def test_d1_program_files_match_heading_and_filename_rules() -> None:
    program_files = sorted(
        p
        for p in DECLARED_DIR.iterdir()
        if p.is_file() and p.name not in {"README.md", "records.md"}
    )
    assert program_files, "expected per-program files in docs/declared-behaviour/"

    seen_headings: set[str] = set()
    seen_names: set[str] = set()
    for path in program_files:
        assert path.suffix == ".md"
        lines = path.read_text(encoding="utf-8").splitlines()
        assert lines, f"{path.name} is empty"
        assert lines[0].startswith("### "), (
            f"{path.name} must start with a '### ' heading on line 1, got: {lines[0]!r}"
        )
        h3_lines = [i for i, line in enumerate(lines, start=1) if line.startswith("### ")]
        assert h3_lines == [1], (
            f"{path.name} must contain exactly one '### ' heading on line 1, found on lines {h3_lines}"
        )
        target = lines[0][4:].strip()
        expected_name = f"{target.rsplit('/', 1)[-1]}.md"
        assert path.name == expected_name, (
            f"heading {lines[0]!r} must live in {expected_name}, not {path.name}"
        )
        assert target not in seen_headings, f"duplicate heading {target!r}"
        assert path.name not in seen_names, f"duplicate file name {path.name!r}"
        seen_headings.add(target)
        seen_names.add(path.name)

    assert (DECLARED_DIR / "fleet-watch.md").read_text(encoding="utf-8").splitlines()[0] == "### bin/fleet-watch"
    assert (DECLARED_DIR / "ctr-bench.py.md").read_text(encoding="utf-8").splitlines()[0] == "### tools/ctr-bench.py"
    assert (DECLARED_DIR / "openapi.md").read_text(encoding="utf-8").splitlines()[0] == "### openapi"


@pytest.mark.covers("D1", "D2")
def test_d1_d2_fleet_bundle_entry_describes_both_layouts_and_gaps() -> None:
    entry_path = DECLARED_DIR / "fleet-bundle.md"
    assert entry_path.is_file()
    text = entry_path.read_text(encoding="utf-8")
    assert text.splitlines()[0] == "### bin/fleet-bundle"
    assert "declared_behaviour" in text
    assert "docs/declared-behaviour.md" in text
    assert "docs/declared-behaviour/" in text
    assert "README.md" in text
    assert "records.md" in text
    # The entry is prose wrapped at the margin: compare with whitespace folded.
    flat = " ".join(text.split())
    assert "no declared-behaviour document" in flat
    assert "two declared-behaviour documents" in flat


@pytest.mark.covers("D2")
def test_d2_bundle_reads_single_file_layout(tmp_path: Path) -> None:
    repo = tmp_path / "single_repo"
    docs = repo / "docs"
    docs.mkdir(parents=True)
    content = (
        "# sample — declared behaviour\n\n"
        "Intro text.\n\n"
        "## Programs\n\n"
        "### bin/z-tool\n\ndeclared\n\n"
        "### bin/a-tool\n\ndeclared\n\n"
        "## Records\n\n"
        "### Event record\n\nfields\n"
    )
    (docs / "declared-behaviour.md").write_text(content, encoding="utf-8")

    bundle = _bundle_json(repo)
    assert _doc_gaps(bundle) == []
    assert isinstance(bundle.get("declared_behaviour"), str)
    assert bundle["declared_behaviour"] == content


@pytest.mark.covers("D2")
def test_d2_bundle_reads_directory_layout_in_byte_order_with_single_blank_lines(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "dir_repo"
    ddir = repo / "docs" / "declared-behaviour"
    ddir.mkdir(parents=True)

    (ddir / "README.md").write_text(
        "# sample — declared behaviour\n\nIntro paragraph.\n\n## Programs\n",
        encoding="utf-8",
    )
    # 'A-prog.md' sorts before 'README.md' in raw byte order, and 'z-prog.md'
    # sorts after 'records.md' in raw byte order; D2 requires README.md first,
    # every other file except records.md in byte order of filename, then records.md.
    (ddir / "A-prog.md").write_text("### bin/A-prog\n\ndeclared\n", encoding="utf-8")
    (ddir / "alpha.md").write_text("### bin/alpha\n\ndeclared\n\n\n", encoding="utf-8")
    (ddir / "beta.md").write_text("### bin/beta\n\ndeclared", encoding="utf-8")
    (ddir / "z-prog.md").write_text("### bin/z-prog\n\ndeclared\n", encoding="utf-8")
    (ddir / "records.md").write_text(
        "## Records\n\n### Event record\n\nfields\n",
        encoding="utf-8",
    )

    bundle = _bundle_json(repo)
    assert _doc_gaps(bundle) == []
    declared = bundle.get("declared_behaviour")
    assert isinstance(declared, str)

    expected_body = (
        "# sample — declared behaviour\n\n"
        "Intro paragraph.\n\n"
        "## Programs\n\n"
        "### bin/A-prog\n\n"
        "declared\n\n"
        "### bin/alpha\n\n"
        "declared\n\n"
        "### bin/beta\n\n"
        "declared\n\n"
        "### bin/z-prog\n\n"
        "declared\n\n"
        "## Records\n\n"
        "### Event record\n\n"
        "fields"
    )
    assert declared.rstrip("\n") == expected_body
    assert "\n\n\n" not in declared


@pytest.mark.covers("D2")
def test_d2_bundle_reports_gap_when_neither_exists(tmp_path: Path) -> None:
    repo = tmp_path / "neither_repo"
    repo.mkdir(parents=True)

    bundle = _bundle_json(repo)
    assert _doc_gaps(bundle) == [
        {
            "target": "docs/declared-behaviour.md",
            "reason": "no declared-behaviour document",
        }
    ]
    assert not bundle.get("declared_behaviour")


@pytest.mark.covers("D2")
def test_d2_bundle_reports_gap_when_both_exist(tmp_path: Path) -> None:
    repo = tmp_path / "both_repo"
    ddir = repo / "docs" / "declared-behaviour"
    ddir.mkdir(parents=True)
    (repo / "docs" / "declared-behaviour.md").write_text(
        "# single\n\n## Programs\n\n## Records\n",
        encoding="utf-8",
    )
    (ddir / "README.md").write_text("# dir\n\n## Programs\n", encoding="utf-8")
    (ddir / "prog.md").write_text("### bin/prog\n\ndeclared\n", encoding="utf-8")
    (ddir / "records.md").write_text("## Records\n", encoding="utf-8")

    bundle = _bundle_json(repo)
    assert _doc_gaps(bundle) == [
        {
            "target": "docs/declared-behaviour.md",
            "reason": "two declared-behaviour documents",
        }
    ]
    assert not bundle.get("declared_behaviour")


@pytest.mark.covers("D2")
@pytest.mark.parametrize(
    ("missing_or_extra", "expected_filename"),
    [
        ("missing_readme", "README.md"),
        ("missing_records", "records.md"),
        ("non_md_file", "notes.txt"),
    ],
)
def test_d2_bundle_reports_gap_on_invalid_directory_layout(
    tmp_path: Path,
    missing_or_extra: str,
    expected_filename: str,
) -> None:
    repo = tmp_path / missing_or_extra
    ddir = repo / "docs" / "declared-behaviour"
    ddir.mkdir(parents=True)

    if missing_or_extra != "missing_readme":
        (ddir / "README.md").write_text("# dir\n\n## Programs\n", encoding="utf-8")
    (ddir / "prog.md").write_text("### bin/prog\n\ndeclared\n", encoding="utf-8")
    if missing_or_extra != "missing_records":
        (ddir / "records.md").write_text("## Records\n", encoding="utf-8")
    if missing_or_extra == "non_md_file":
        (ddir / "notes.txt").write_text("not markdown\n", encoding="utf-8")

    bundle = _bundle_json(repo)
    doc_gaps = _doc_gaps(bundle)
    assert len(doc_gaps) >= 1
    assert any(expected_filename in g.get("reason", "") for g in doc_gaps), (
        f"expected gap reason naming {expected_filename!r}, got {doc_gaps!r}"
    )
    assert not bundle.get("declared_behaviour")


@pytest.mark.covers("D1", "D2")
def test_d1_d2_live_repository_bundle_has_no_doc_gap_and_matches_surface() -> None:
    bundle = _bundle_json(REPO_ROOT)
    assert _doc_gaps(bundle) == []

    declared = bundle.get("declared_behaviour")
    assert isinstance(declared, str) and declared.strip()

    records_split = declared.split("\n## Records\n", 1)
    assert len(records_split) == 2, "assembled declared_behaviour must contain ## Records"
    programs_part = records_split[0]
    declared_headings = {
        line[4:].strip()
        for line in programs_part.splitlines()
        if line.startswith("### ")
    }

    cli_paths = {
        c["path"]
        for c in bundle.get("clis", [])
        if isinstance(c, dict) and isinstance(c.get("path"), str)
    }
    gap_targets = {
        g["target"]
        for g in bundle.get("gaps", [])
        if isinstance(g, dict) and isinstance(g.get("target"), str)
    }
    assert declared_headings == (cli_paths | gap_targets)


@pytest.mark.covers("D3")
def test_d3_test_lane_doc_names_both_layouts() -> None:
    test_lane_doc = (REPO_ROOT / "docs" / "test-lane.md").read_text(encoding="utf-8")
    assert "docs/declared-behaviour.md" in test_lane_doc
    assert "docs/declared-behaviour/" in test_lane_doc


@pytest.mark.covers("D3")
def test_d3_declared_behaviour_and_fleet_bundle_test_suites_pass() -> None:
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTEST_XDIST_")}
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:xdist",
            "tests/test_declared_behaviour.py",
            "tests/test_fleet_bundle.py",
        ],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, (
        f"pytest failed ({proc.returncode}):\n{proc.stdout}\n{proc.stderr}"
    )

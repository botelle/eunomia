"""Plan 0274: the declared-behaviour and operator documents state what is built."""
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

LANE_DOCS = ["docs/test-lane.md", "docs/declared-behaviour/fleet-lane.md"]
DEPS_DOCS = ["docs/deps-status.md", "docs/declared-behaviour/fleet-deps.md"]
ATTEST_DOCS = ["docs/fleet-attest.md", "docs/declared-behaviour/fleet-attest.md"]


def _read(rel):
    path = ROOT / rel
    assert path.is_file(), f"{rel} is missing"
    return path.read_text(encoding="utf-8")


def _flat(rel):
    # Lower-case, with line wrapping and markup emphasis folded away.
    text = _read(rel).lower().replace("*", "").replace("`", "")
    return " ".join(text.split())


@pytest.mark.parametrize("rel", LANE_DOCS)
def test_lane_docs_name_all_three_workflow_directories(rel):
    text = _read(rel)
    for directory in (".forgejo/workflows", ".gitea/workflows", ".github/workflows"):
        assert directory in text, f"{rel} does not name {directory}"


@pytest.mark.parametrize("rel", LANE_DOCS)
def test_lane_docs_describe_the_check_at_landing(rel):
    assert "at landing" in _flat(rel)


@pytest.mark.parametrize("rel", DEPS_DOCS)
def test_deps_docs_drop_the_false_override_sentence(rel):
    assert "neither suppresses nor satisfies" not in _flat(rel)


@pytest.mark.parametrize("rel", DEPS_DOCS)
def test_deps_docs_describe_the_dangling_reread(rel):
    assert "dangling" in _flat(rel)


@pytest.mark.parametrize("rel", ATTEST_DOCS)
def test_attest_docs_give_the_per_snapshot_path(rel):
    assert "protection/<owner>/<repo>/" in _read(rel)


def test_ci_doc_names_the_not_a_real_reader_list():
    assert "NOT_A_REAL_READER" in _read("docs/ci.md")

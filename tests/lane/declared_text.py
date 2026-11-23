"""The repository's declared-behaviour text, whichever layout holds it.

A lane test that checks what the declared-behaviour document says reads it
through `declared_text()` instead of opening a path. The document is one file,
`docs/declared-behaviour.md`, or a directory, `docs/declared-behaviour/`, with
one Markdown file per program. Which one a repository uses is its own choice,
and a test of what the document says should not fail when the layout changes.

This is a helper, not a test: its name does not start with `test_`, so pytest
does not collect it. It reads files only. It does not import or run anything
from `bin/`, so a lane test that uses it is still a black-box test.
"""
from __future__ import annotations

from pathlib import Path

SINGLE_FILE = Path("docs") / "declared-behaviour.md"
DIRECTORY = Path("docs") / "declared-behaviour"


def declared_text(repo_root: Path) -> str:
    """Every word of the declared-behaviour document under `repo_root`.

    The single file, when it is there. Otherwise every `*.md` file directly
    inside the directory, joined in file-name order. Raises FileNotFoundError,
    naming both paths, when the repository has neither, and when the directory
    holds no Markdown file.
    """
    single = repo_root / SINGLE_FILE
    if single.is_file():
        return single.read_text(encoding="utf-8")
    directory = repo_root / DIRECTORY
    parts = sorted(directory.glob("*.md")) if directory.is_dir() else []
    if not parts:
        raise FileNotFoundError(
            f"no declared-behaviour document: neither {single} "
            f"nor any *.md file in {directory}")
    return "\n".join(p.read_text(encoding="utf-8") for p in parts)

#!/usr/bin/env python3
"""pagepolicy.py — which class a page belongs to (plan 0283).

`classify(title, body)` answers `page`, `digest` or `log` from the rules in
`config/pages.conf`, first match wins. Only `page` pushes at once; the senders
in bin/orchestrator, bin/fleet-watch, bin/fleet-leak-watch and bin/fleet-orphans
consult it before sending.

Fails loud: a title no rule matches, a conf that is missing or unreadable, and
a line that will not parse all answer `page` (the last three also write one line
to stderr). It never raises. The conf is read on every call, so an edit takes
effect on the next page.

Loaded by path (SourceFileLoader) like the other bin/ helpers.
"""
import os
import re
import sys
from pathlib import Path

CONF = Path(__file__).resolve().parent.parent / "config" / "pages.conf"
CLASSES = ("page", "digest", "log")

_RULE = re.compile(
    r'^class:\s*(?P<cls>\w+)\s+title:\s*"(?P<title>[^"]*)"'
    r'(?:\s+body:\s*"(?P<body>[^"]*)")?\s*$')


def _parse(text):
    """[(class, title_prefix, body_substring_or_None)]; raises ValueError."""
    rules = []
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = _RULE.match(line)
        if not m or m.group("cls") not in CLASSES or not m.group("title"):
            raise ValueError(f"line {n}: cannot parse {line!r}")
        rules.append((m.group("cls"), m.group("title"), m.group("body")))
    return rules


def classify(title, body=""):
    try:
        # EUNOMIA_PAGES_CONF is a test seam: a suite that exercises a pager's
        # own dedupe through its output points it at a conf that pages.
        conf = os.environ.get("EUNOMIA_PAGES_CONF") or CONF
        rules = _parse(Path(conf).read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError) as e:
        sys.stderr.write(f"pagepolicy: {e.__class__.__name__} reading pages.conf "
                         f"({e if isinstance(e, ValueError) else 'unreadable'}) "
                         "— classing as page\n")
        return "page"
    title, body = str(title or ""), str(body or "")
    for cls, prefix, needle in rules:
        if title.startswith(prefix) and (needle is None or needle in body):
            return cls
    return "page"

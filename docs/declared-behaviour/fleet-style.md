### bin/fleet-style

declared

**Purpose.** The one decision on whether a pull request takes the style review
(ADR-0025 §3) and whether the screenshots committed for it are valid evidence
(§6-§7). It reads `config/style-review.json` beside itself and changes nothing.

**Exit codes.**
- `0`: `declared`, `route` and `verify` decided, including "the repository is not
  declared", "routed to the full review" and "the evidence is not ok".
- `1`: a decision could not be made (an unreadable input, a failing git call, a
  value that is not a commit hash). A caller treats this as the full review.
- `2`: `declared` found the declaration file malformed, naming the line and the
  rule; also argparse's own exit on malformed CLI arguments.

**Binary-ness (plan 0277).** `route` decides whether a changed path is binary
with attributes neutralised: `git diff --numstat` runs against the git dir alone
(no work tree, from an empty temporary directory) with
`core.attributesFile=/dev/null` and, where git supports it, `--attr-source` set
to the empty tree. A path is binary on any signal: that numstat answer, a suffix
in `BINARY_SUFFIXES`, or a NUL in the first 8000 bytes of its blob on either
side that has one (a side with no entry is skipped). A path on neither side, a
gitlink or other non-blob entry, a failing git call, and a changed path from the
forge's list that has no numstat record are all `Undecided` (exit `1`, the full
review). A changed `.gitattributes`, at any depth, is never style: `route`
sends it to the full review naming the path, and a declared pattern whose last
segment is not `**` and can match that name is refused at declaration.

**Writes.** None. `route` asks `fleet-models reviewers` for the ordinals and
`verify` reads the producer's record under the fleet directory; neither is
modified.

**Shape.** `route` prints `position`, `review`, `reasons`, `evidence_id`,
`evidence_folder` and `screenshot`; `verify` prints `ok`, `folder`, `code_head`,
`problems`, `images` and `total_bytes`. Both are specified in `docs/style-review.md`.


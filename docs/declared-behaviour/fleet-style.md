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

**Writes.** None. `route` asks `fleet-models reviewers` for the ordinals and
`verify` reads the producer's record under the fleet directory; neither is
modified.

**Shape.** `route` prints `position`, `review`, `reasons`, `evidence_id`,
`evidence_folder` and `screenshot`; `verify` prints `ok`, `folder`, `code_head`,
`problems`, `images` and `total_bytes`. Both are specified in `docs/style-review.md`.


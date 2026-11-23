### bin/fleet-leak-watch

declared

**Purpose.** A detection backstop, not a prevention control: scans
newly-appended bytes of session transcripts for the shape of a leaked
credential (several vendor token shapes, a JWT, a private-key header, a
cloud access-key id, and — under `--paranoid` — noisier shapes such as long
hex runs or `key: value` assignments), and pages once per distinct
finding.

**Exit codes.** `0` always on completion, in both normal and `--dry-run`
modes; `2` on malformed flags. No other exit path exists.

**Writes.**
- A state file (path shape under the fleet's data area) recording, per
  scanned transcript, the byte offset already scanned, and a list of
  dedupe keys already paged. Written atomically; not written at all under
  `--dry-run`.
- No file, event, or database write this tool produces ever contains the
  matched secret text itself — only its hash, the matched rule's name, the
  transcript's relative path, and a line number.
- On a new, non-duplicate, non-fixture finding: sends a plain-text alert
  (naming the rule, transcript path, and line) through a configurable push
  channel if one is set, else prints it to stdout; either way appends one
  row to the fleet's shared page log recording the attempt.
- Recognises and discounts (but still counts, in its own summary) matches
  that are the test suite's own placeholder credential, so it never pages
  on its own fixtures.

**Shape.** Reads only the `tool_result` content of session transcripts —
never prompt or assistant text — so a credential a tool call surfaced can
be caught without scanning the model's own reasoning or output.


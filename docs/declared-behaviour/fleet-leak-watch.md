### bin/fleet-leak-watch

declared

**Purpose.** A detection backstop, not a prevention control: scans
newly-appended bytes of session transcripts for the shape of a leaked
credential (several vendor token shapes, a JWT, a private-key header, a
cloud access-key id, and — under `--paranoid` — noisier shapes such as long
hex runs or `key: value` assignments), and pages once per distinct
value, however many transcripts and rules turn it up (one page names every
rule that matched it, and the value's 1-based absolute line). A `private-key`
finding still pages once per transcript until plan 0297 lands.

**Exit codes.** `0` always on completion, in both normal and `--dry-run`
modes; `2` on malformed flags. No other exit path exists.

**Writes.**
- A state file (path shape under the fleet's data area) recording, per
  scanned transcript, the byte offset already scanned and a `lines` map
  (the line count up to that offset), and a list of dedupe keys already
  paged, which are hashes of the value. Written atomically; not written at all under
  `--dry-run`.
- No file, event, or database write this tool produces ever contains the
  matched secret text itself — only its hash, the matched rule's name, the
  transcript's relative path, and a line number.
- On a new, non-duplicate, non-fixture finding: sends a plain-text alert
  (naming the rule, transcript path, and line) through a configurable push
  channel if one is set, else prints it to stdout; either way appends one
  row to the fleet's shared page log recording the attempt.
- An undelivered secret-shape page (no channel, or the send failed) is sent
  again on later runs until one send is delivered; each attempt that
  finishes appends its own page row (`delivered: false` until one succeeds; an
  abandoned attempt that is still running when the process exits is killed before it writes one, but one that finishes between the cutoff and exit may still write its row, `delivered: true` included, while the page stays waiting and is sent once more). A run starts at most 3
  re-sends, oldest first, and at most 15 s of it goes to them before the
  transcript scan and guard-log check; pages not reached wait for the next
  run, and a failed page goes to the back of the queue. A send still running
  at 15 s is not cut short: the scan and guard-log check go ahead, then the
  run waits for it until 80 s after the run began (one angelia send's own
  worst case: 60 s token command + 10 s + 5 s), under the 120 s launchd
  interval so the next run is not skipped. A send that outlasts that is
  abandoned, goes to the back of the queue marked stalled, and may page the
  same value once more; its next re-send goes to ntfy alone (if set), so a hung
  angelia cannot keep the page from a working fallback, and a failed or abandoned ntfy-only
  send clears the mark so angelia is tried again (the channels alternate). This is because a send's timeouts are per socket operation and DNS has none.
  There is no backoff, so a recovered channel with fast sends delivers n waiting
  pages within ceil(n/3) runs (sends of about 5 s: three fit the 15 s budget);
  sends slower than that fit fewer per run, down to one, so draining then
  takes up to n runs; a run stops re-sending at its first failure, so a down
  channel appends one failed row (and one token-helper call) per run. With no
  channel configured nothing is re-sent (no row per run) until one is set.
  The run summary's "new alert(s)" counts only pages delivered at first send.
  For a waiting page the state file holds
  a `pending` map from the value's hashed key to the transcript path, line
  and rule names — never the matched text.
- Recognises and discounts (but still counts, in its own summary) matches
  that are the test suite's own placeholder credential, so it never pages
  on its own fixtures.

**Shape.** Reads only the `tool_result` content of session transcripts —
never prompt or assistant text — so a credential a tool call surfaced can
be caught without scanning the model's own reasoning or output.

**Page classes (plan 0283).** Before it sends, `_notify` asks `config/pages.conf` (through `bin/pagepolicy.py`) for the page's class. A `page` is sent as before. A `digest` or `log` page is not sent: its row is still written to the shared page log, with `delivered: false`, the class as `detail`, and a `class` key, and the function returns true so no caller retries a page that was deliberately not sent. Every row the log receives carries `class`. An unclassified title is a `page`.

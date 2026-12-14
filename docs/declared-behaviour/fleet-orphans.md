### bin/fleet-orphans

declared

**Purpose.** A read-only scanner, meant to run on a schedule, that walks
every configured repository's non-default branches and classifies each as
an orphan (content not on the default branch, not covered by any pull
request, and older than an age threshold), stale (already landed by some
other path, such as a squash merge that left the branch undeleted), or
quiet (uncovered but still young) — and pages once per newly discovered
orphan. It never deletes, closes, or comments on anything.

**Exit codes.**
- `0`: scan completed, no unresolved read failures, no orphans found.
- `1`: scan completed cleanly but at least one orphan branch was found.
- `2`: one or more branches or repositories could not be classified
  (token-helper failure, an unreadable repository search, branch list,
  pull-request list, pull request, or commit walk, an unusable default
  branch, a branch that shares no history with the default branch, a
  touched path outside the set of characters the tool will send, a
  repository that dropped out of visibility between runs, or a malformed
  configuration row) — this takes priority over reporting orphans, since
  an incomplete scan must never be reported as "no orphans" or conflated
  with a clean orphans-found result. Each such line names the read that
  failed and the status it was given. Numerically the same code argparse
  itself uses on a malformed invocation, so from the exit code alone a
  caller cannot distinguish "the scan ran and hit trouble" from "the scan
  never ran".

**Writes.**
- A state file (JSON) recording findings already paged (keyed by
  repository and commit, so a given orphan is paged at most once ever),
  the set of repository names seen on the last full scan (to detect one
  silently disappearing), and, for each failure reason, a short digest
  of the set of failures it was last paged for. Written atomically; not
  written under `--dry-run`.
- A push notification per newly found orphan, and one per failure reason
  whenever that reason's set of failures differs from the set last paged
  — carrying the count and the first failure — through a configurable
  channel if set, else a stderr line; either way recorded to the fleet's
  shared page log. An unchanged set of failures is not paged again.
- Only read calls to the forge (repository search, get-repository,
  list-branches, the pull-request index, get-pull, list-commits,
  get-contents) — no branch, pull request, issue, or comment is ever
  created, modified, or deleted.
- No event emitted; no database write.
- Stdout: a scan-summary line, a line naming any repository left out
  by its configuration row, then one line per stale or orphan branch
  found. Stderr: one line per read failure, plus notification lines when
  the push channel is unconfigured or fails.

**Shape.** "Landed" is determined structurally, not by commit count: the
tool walks every path a branch's own commits touched and checks whether
the same content is reachable in the default branch's own history of that
path, so a rebased or squash-merged branch is correctly recognised as
landed even though its raw commit list never appears on the default
branch. A path the default branch has never carried has not landed; that
is an answer, kept apart from a read that failed. The default branch's
history is read once per repository, each pull request that can cover a
branch (open, or closed without a merge) is read singly, and commit
history is requested without diff statistics or file lists except for the
commits a branch has that the default branch does not.

`UNDECIDED:` (named in the tool's own source) the credential it uses is a
full read/write-scoped token even though every call it makes is a read,
because no read-only credential currently exists on this fleet — a known,
accepted gap rather than something this tool closes.

**Page classes (plan 0283).** Before it sends, `_notify` asks `config/pages.conf` (through `bin/pagepolicy.py`) for the page's class. A `page` is sent as before. A `digest` or `log` page is not sent: its row is still written to the shared page log, with `delivered: false`, the class as `detail`, and a `class` key, and the function returns true so no caller retries a page that was deliberately not sent. Every row the log receives carries `class`. An unclassified title is a `page`. Orphan and trouble pages are `digest`.

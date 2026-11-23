### bin/fleet-cr

declared

**Purpose.** The change-request queue used when a lane needs a change made
to a file it doesn't own: `file` submits a request; `apply`/`reject`
transition it, gated to the session holding an active integrator-role
lease on that repository; `list` reads the queue.

**Exit codes.**
- `0`: success for `file`, `apply`, `reject`, `list`.
- `1` (this program uses no other numeric code of its own; every refusal
  exits this way), grouped by cause: a patch argument exceeding the size
  cap, unreadable, or not valid text; the per-lane id counter unreadable or
  torn (refused before anything is written, to protect the guarantee that
  an id is never reused); the counter's own atomic write failing; `apply`
  or `reject` invoked by a session with no active integrator-role lease on
  the target repository; acting on an id that doesn't exist or isn't in
  the filed state (a transition happens at most once); `list --state`
  given a value outside the closed state set; anything the shared record
  validator rejects — malformed shape, an invalid repository/lane/id
  shape, neither intent nor patch given, an oversized field, or content
  matching a secret-shaped pattern in the intent, patch, or target (this
  queue is rendered into a tree read by internal tooling, so secret-shaped
  content is refused outright, naming only the rule that matched, never
  the content).
- argparse's own exit 2 on malformed CLI arguments or a missing subcommand.

**Writes.**
- One JSON file per change request (path shape: a directory tree keyed by
  repository and lane, filename `<lane>-<nnn>.json`), written
  temp-file-then-rename. Fields as in the Change-request record shape
  below, plus `applied_commit`/`applied_at` once applied.
- A per-lane monotonic counter file, never reused even across deletions,
  written with an explicit fsync of both the file and its directory.
- Lock files used only to serialise filing and transitions.
- Events: `cr-filed` on a successful `file` (detail: the id, repository,
  lane, target); `cr-applied` on a successful `apply` (detail: the id,
  repository, applying commit, lease). No event on `reject` — the closed
  event-type set has no rejection type; the queue record itself is the
  only record of a rejection, by design.
- Stdout: `file` prints the newly allocated id; `apply`/`reject` print the
  id acted on; `list` prints JSON or one fixed-width text line per record,
  with control characters stripped so a hand-edited record cannot forge a
  terminal escape sequence.
- No database table; no forge object — a change request is a fleet-local
  queue, and the actual change still lands only through a normal pull
  request.


### bin/fleet-pin-advance

declared

**Purpose.** Fast-forwards a stale, detached-HEAD "pin" worktree — the kind
every scheduled or background unit reads instead of a session's own
checkout — onto its configured upstream, but only once a check confirms
the target repository's default branch is protected, i.e. reaching that
commit already required a reviewed merge. Never restarts any process that
reads the pin.

**Exit codes.** `0` always on a normal run, including "nothing configured
to advance" and "another instance is already running" (a non-blocking
single-instance lock, so a second run exits cleanly rather than racing).
`2` on malformed flags. Per-pin failures are collected and reported, never
turned into a nonzero process exit.

**What it refuses** (reported per pin, process still exits 0): a pin that
isn't cleanly stale (dirty tree, attached branch, missing worktree, not a
repository, unreachable upstream); a stale pin whose current head isn't an
ancestor of the target; uncommitted local changes immediately before the
checkout; a repository the protection check can't resolve or won't vouch
for.

**Writes.**
- Its own non-blocking lock file.
- `<fleet dir>/pin-wake/` — created on every run if it is missing, so the
  directory exists for `launchd/org.eunomia.fleet-pin-advance.plist`'s
  `WatchPaths` to watch even before `bin/fleet-depsd` has ever written to
  it. Never read or cleared here — `bin/fleet-depsd` is the only writer of
  anything inside it (plan 0250).
- On advance: moves the pin worktree's detached head to the new commit —
  nothing else in that worktree changes.
- `<fleet dir>/pin-advanced` (plan 0250): written once per run, only when at
  least one pin genuinely advanced (never on a create, and never on
  `--dry-run`) — `{"at", "pins": [{"path", "commit"}, ...]}` for every pin
  this run advanced. A temp file in the same directory, then `os.replace`d.
  A run that advances nothing leaves the file alone. Read by
  `bin/fleet-depsd`'s resident `serve`, by modification time and size only
  — never its content — to re-check held `pin:` dependencies sooner than
  its poll backstop.
- Event `pin-drift` (reused, not a new event type), `detail` recording the
  path, ref, the transition from stale to current, and the action taken
  with old and new commits.
- A push notification stating a restart is due and that this tool never
  performs one itself, recorded to the fleet's shared page log the same
  way `fleet-leak-watch` records its own.
- Stdout: one line per advanced pin, plus a summary count of advanced
  versus refused.

**Installed-copies check (plan 0246).** On every run, whether or not
anything advanced, compares each pin path named in
`config/installed-copies.conf` against the files a root-owned install step
has copied out of it (the SHA-256 of each pair). Runs under the same
non-blocking single-instance lock as the advance pass — the lock is held
across both, not released in between — so an overlapping run can never race
this check's own state read-modify-write. Installs, copies and `sudo`s
nothing — it only pages:
- `Installed files are behind their pin`: the pin path, its short commit,
  the count, and up to ten of the differing installed paths (`and N more`
  past that), each tagged `(missing)` or `(unreadable)` when that is why it
  differs. Sent once per distinct differing list; an unchanged list on the
  next run pages nothing, a changed list pages again, and a page that fails
  to deliver is retried on the next run rather than being marked sent.
- `Installed files match their pin again`: sent once, only after a `differ`
  page for that pin had been delivered.
- No page carries a command, a file's contents, or a digest.
- A pin path with no `config/installed-copies.conf` rows is not checked. A
  listed pin path that is not a directory on this host is reported on
  stdout and skipped, not paged — a host that does not carry that pin has
  nothing installed from it.
- State: one file per pin path under `<fleet dir>/installed-copies/`.
- A malformed `config/installed-copies.conf` (bad row, non-absolute path, a
  `..` in the relative file, or a duplicate installed path) refuses the
  whole file with the line number and is reported as a WARN; it does not
  stop the advance pass above.
- A state-write failure for one pin path (its state directory or file
  unwritable) is reported as a WARN and costs only that pin a retried page
  on the next run; it does not stop the comparison of the pin paths after
  it.


# A merge reinstalls the root-owned copies, with no password

`bin/fleet-root-install run` (plan 0254, ADR-0034) is a root LaunchDaemon:
within a few minutes of a pin moving, it reinstalls every file
`config/installed-copies.conf` names that is behind it, taking the content
from root's own clone of `main` and never from the account every agent runs
as. Before this, every one of those reinstalls needed the owner at a
terminal, typing a password (plan 0251) — three times, 2026-11-17 through
2026-11-19, with review on one seat stopped for up to seven hours each time
until that happened.

## Install

This program, its unit, its configuration, the deploy key and the
known-hosts file it reads are all installed by the owner, by hand, each
time one of them changes — never by this repository's own merges. The one
script that does it is operator/hosttools plan 0035. The sudoers files
on this host are the owner's to install in the same way; this job adds no
sudoers line and never writes one. This repository's own
pull request only ships the source; nothing on opshost changes until that
script runs.

## What it does, each run

1. Reads root's own configuration, `/usr/local/etc/fleet/root-install.conf`:
   which clone holds the manifest, which clone backs each pin, and which
   installed paths root allows this job to replace at all. Refuses the
   whole file, naming the line, on anything malformed, and refuses to run
   at all unless the file, every named clone, the deploy key and the
   known-hosts file are owned by root and writable by nobody else.
2. Fetches each clone's `origin/main` with the deploy key only root can
   read. A clone that cannot be fetched is used as it stands, and the
   result says so.
3. Reads `config/installed-copies.conf` as a blob of the manifest clone's
   `origin/main` — never from a working tree — with its own parser, kept
   to the same rules `fleet-pin-advance`'s does, on purpose, so a test can
   hold the two to one answer without this file importing that one.
4. For each pin the manifest names rows for, reads the pin's own `HEAD`
   file as bytes (never by running git there, because the pin's own
   configuration can name a program for git to run) and decides whether
   its commit is one this job may install: on `origin/main` or an ancestor
   of it in root's clone, and never older than the commit this job itself
   last installed for that pin.
5. For each row of a pin whose commit was accepted, replaces the installed
   file only when it is on root's `allow` list, under
   `/usr/local/libexec/fleet/`, not one of the paths this job never
   installs (itself, the secret guard, `INSTALLED`, or anything under that
   tree's `config/` or `sbin/`), and already exists as a root-owned
   regular file. The replacement keeps the existing file's group and mode,
   and is verified by digest after the `install` call.
6. Records, per pin, the commit it installed (so a later run's floor is
   this run's result, never a hand install) and a result file naming every
   pin's commit or skip reason, and every row's word. Prints the same
   lines to stdout.

## What to do about a skip or a failure

`bin/fleet-root-install status` prints the last run's result without
needing root. The result file is
`/usr/local/var/fleet/root-install-result.json`; the commit last installed
for each pin is beside it, in `/usr/local/var/fleet/root-install-state.json`.
Every reason below is quoted as the result prints it, and is declared in
`docs/declared-behaviour/fleet-root-install.md`. Most are the job correctly
declining to act on something it cannot verify.

A pin skipped whole (none of its rows are touched):

- **`pin HEAD is not a commit id`.** The pin's `HEAD` does not resolve to a
  40-character commit id: its `HEAD` names a branch instead of a commit,
  or the pin is damaged. The job reads `HEAD` as a file and follows no
  branch name, so look at the pin and put it back at a commit. Nothing is
  installed for it until then.
- **`no root clone for this pin`.** Root's configuration has no `pin` row
  for it. The owner adds the row, and the clone it names, with the
  hosttools script below; until then this pin's files are reinstalled by
  hand.
- **`commit is not on main`.** The pin's commit is not `origin/main` in
  root's clone, nor an ancestor of it. Either the pin holds something that
  never merged (investigate: this is the case the job exists to refuse), or
  root's clone could not fetch and is behind; the result says when a fetch
  failed, and the next run that fetches clears it.
- **`commit is older than the last install`**, or **`no install recorded
  yet and the pin is not at main`.** This job never goes backwards. Rolling
  a pin's installed files back to an older reviewed commit is an owner
  step, by hand, with `sudo install`: the same reinstall
  `bin/fleet-install-copies` (plan 0251) already does, run once for that
  file.

A row skipped (nothing is installed for it):

- **`not on root's list`**, or **`never installed by this job`.** A file
  newly added to `config/installed-copies.conf` is installed by hand once,
  and the owner adds its installed path to root's own configuration before
  this job will ever touch it (ADR-0034 §5). The job's own program, its
  unit, its configuration and the secret guard are never installed by this
  job, by design; see `docs/secret-guard.md` for the guard's own reinstall.
- **`outside the install root`.** The row's installed path resolves outside
  `/usr/local/libexec/fleet/`, usually through a symlink. The owner looks
  at what the path points at and removes the link; this job never follows
  one out of its tree.
- **`missing`**, **`not a regular file`**, or **`not root-owned`.**
  Something removed or replaced the installed file outside this job.
  Investigate before reinstalling by hand; this job creates nothing.
- **`not a file at this commit`.** The manifest names a file that is not a
  regular file in root's clone at the pin's commit: the row is wrong, or
  the file was moved. Fix the row in `config/installed-copies.conf` by pull
  request; the row installs on the run after that merge reaches the pin.

Not a skip:

- **A row failed.** The `install` call ran but the file's digest did not
  match the blob afterward. The pin's state is not advanced past its last
  good commit, so the next run tries this row again once the problem is
  fixed; it is not silently skipped forever.
- **A clone could not be fetched.** The run used that clone as it stood.
  If that clone is also stale, the files behind it stay behind until a
  later run's fetch succeeds.

Plan 0246's own page ("installed files are behind their pin") still comes
from `fleet-pin-advance`, on its own schedule, and still means exactly what
it meant before this job existed: the "files now match again" page that
follows it is this job's own install catching up, nothing else changed in
how or when the first page is sent.

## Residual

A merge to talos or eunomia `main` now reaches a reviewer account with no
password at all. Branch protection on those two repositories is the
control that stands in front of that; weakening it weakens this.

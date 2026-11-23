# ADR-0034 — A root job installs the root-owned copies, from its own clone of `main` and nothing the owner's account can write

- **Status:** Accepted
- **Date:** 2026-11-20
- **Deciders:** the operator (owner/merger)
- **Amends:** plan 0251 §3, "`install` is only ever run by a person at a terminal. No launchd unit…": that boundary still binds `bin/fleet-install-copies`, which stays a command for a person. It no longer means the owner's password is the only way a listed file is installed
- **Does not amend:** `docs/secret-guard.md` and #222. The secret guard, its patterns file and its `INSTALLED` record are reinstalled by hand, as now (§5)
- **Spec-impact:** none (`SPEC.md` says nothing about installed copies or root)
- **Relates:** plan 0246 (the page when installed files fall behind a pin), plan 0250 (a merge moves the pin within a minute), plan 0251 (one owner command reinstalls them), plan 0254 (the work this record allows), `config/installed-copies.conf`

## Context

Some fleet files are installed as root so that an agent cannot change them:
today the talos reviewer wrappers under `/usr/local/libexec/fleet/`. A merge
that changes one moves the pin within a minute, and the installed copy stays
old until the owner types a password. The dispatcher refuses a copy that
differs from its pin, so every review on that seat stops in between.

The owner's account cannot be the source for a root install. Every agent runs
as that account today, so a pin in the owner's home, its refs, its config file
and any wake file are all things an agent can write.

## Decision

**1. One root job may install the files listed in
`config/installed-copies.conf`, with no person present.** The decision to
install is the merge to a protected `main`, not a password.

**2. Root reads only what root fetched.** The job keeps its own clone of each
repository, owned by root, fetched with a read-only deploy key only root can
read, from a host whose key is pinned in a root-owned file. The list of files
comes from root's clone of this repository at `origin/main`. The files come
from root's clone of the repository the row's pin belongs to. Nothing is read
from a path the owner's account can write, with one exception in §3.

**3. The owner's pin says which reviewed commit, never what the content is.**
The dispatcher compares an installed file with the pin, so the two must hold
the same commit. The job reads the pin's HEAD commit id as bytes from a file
and uses it only as a name: it installs that commit's blob from root's own
clone, and only when the commit is `origin/main` there or an ancestor of it.
Root never runs git, or any other program, with the pin as its directory,
because the pin's own configuration can name a program to run.

**4. Never backwards from the last install.** The job records, in a
root-owned file, the commit it last installed for each pin, and refuses a
commit that is not that one or a descendant of it. Going back is an owner
step, by hand. This is a floor, not a guarantee of the newest: whoever can
write the pin can still hold it at any reviewed commit from that floor
onward, as they can today.

**5. It replaces only files the owner has listed to root, and nothing else.**
Root's own configuration, which the owner writes with a password, lists each
installed path the job may replace. A row in `config/installed-copies.conf`
for a path not on that list is skipped, so a merge can change a listed file's
content and can never add a file to what root rewrites. A listed path must
already exist as a regular root-owned file, and keeps its mode and group. The
job never creates a file. The list never holds the secret guard, its patterns
file or its `INSTALLED` record, a sudoers file, or the job's own program,
unit or configuration, and the job refuses those paths even if they are
listed.

**6. A wake is a nudge.** Any file the job is started by may be written by
anyone. The job takes nothing from it.

## Consequences

- A merge to talos or eunomia `main` can now change the content of a file on
  root's list without the owner's password. Today that list is the talos
  reviewer files, so what it reaches is what runs as a reviewer account. Branch protection on those two
  repositories is what stands in front of that, and weakening it weakens
  this.
- The job, its launchd unit, its configuration, the deploy key and the
  sudoers files are installed by the owner, by hand, each time they change.
- A file newly added to `config/installed-copies.conf` is installed by hand
  once, and the owner adds its path to root's list before the job will touch
  it.
- When agents run under their own uid, the pin stops being agent-writable.
  Nothing here needs to change for that.

## What is still not permitted

- Reading the file list, a file's content, a repository URL or anything else
  from the owner's account, other than the pin's HEAD commit id of §3.
- Running a program as root in a directory the owner's account can write.
- Rewriting the secret guard, its patterns or its `INSTALLED` record
  (`docs/secret-guard.md`).
- A `NOPASSWD` rule, or any other way for the owner's account to start an
  install as root with arguments of its choosing.
- Installing from a commit that is not on root's `origin/main`.
- Sending a page, or holding any forge or vault credential other than the
  deploy key, as root.

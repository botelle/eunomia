# eunomia — declared behaviour

This document restates, for a reader outside this project, the externally
observable behaviour of every program eunomia ships: what each one exits
with, what it writes, where, and in what shape. It is not the specification.
`SPEC.md` is authoritative; where the two disagree, this document is the one
that is wrong, and it gets corrected — never the reverse.

Every name eunomia's own contract-generation tool (`fleet-bundle`) reports —
every program it can describe and every one it can only report as a gap — is
listed below exactly once, in one of two states:

- **declared** — every exit code and what it means, and everything the
  program writes: files, streams, and any object it creates on the forge
  (the git-hosting service this fleet uses), each with the shape of what
  lands there.
- **undeclared — `<class>`** — the program is out of scope for this
  document, with the reason named. A name never simply disappears; an
  absence with no class attached cannot be told apart from an oversight.

Some entries below say `UNDECIDED:` — an exit code or an output shape this
document's own writing exposed as never having been decided by anyone. That
is recorded as a finding, not silently resolved.

## Programs


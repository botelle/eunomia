### bin/fleet-prepush

undeclared — hook

The body of the git pre-push hook: given the remote and the refs being
pushed, blocks a push only on positive evidence of a lease conflict or
ownership violation, and otherwise degrades open with a warning on any
infrastructure failure. Invoked by git itself, never directly by a lane or
session, and never mutates the lease store.


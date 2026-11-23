### bin/fleet-secret-guard

undeclared — hook

A pre-tool-use hook that blocks a read or write call before it can pull a
credential file into a session's transcript, matching against a
configurable rules file of path and command patterns. Fails open on an
unrelated runtime error but fails closed (blocks everything) if its own
rules file is unreadable or malformed. Invoked by the hook mechanism,
never directly by a lane or session.


### bin/fleet-secret-guard

undeclared — hook

A pre-tool-use hook that blocks a read or write call before it can pull a
credential file into a session's transcript, matching against a
configurable rules file of path and command patterns. Its Keychain rows
refuse `security find-generic-password`/`find-internet-password` with a display
flag and `dump-keychain -d`, including quoted and backslashed forms, and
`security` run with `-i` or `-p` before its verb (plan 0271). Fails open on an
unrelated runtime error but fails closed (blocks everything) if its own
rules file is unreadable or malformed. Invoked by the hook mechanism,
never directly by a lane or session.


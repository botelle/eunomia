### bin/fleet-heartbeat

undeclared — hook

Invoked after every turn by the stop hook to touch a session's liveness
file, optionally relaying the touch over an already-open remote channel
when the session runs off the primary host. Never invoked directly by a
lane or session; always exits 0 and writes nothing to stderr, since a stop
hook's stderr can surface into the user's own terminal.


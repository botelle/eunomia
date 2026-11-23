### bin/fleet-bind

undeclared — hook

Invoked by the session-start hook to bind a session's id to the operating
system process serving it, writing one liveness/ownership record under
the fleet tree. Never invoked directly by a lane or session; always exits
0 and is deliberately silent on stdout/stderr, since a session-start
hook's own stdout is injected into the session's context.


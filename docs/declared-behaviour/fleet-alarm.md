### bin/fleet-alarm

declared

**Purpose.** Sends one push notification through angelia and nothing else. It
reads the title (first line) and the body (the rest) from stdin. It uses only
the standard library and loads no other program in `bin/`, so it works when
the usual paging path will not load. It does not consult the page-class
configuration, so what it is given is always pushed, and it has no fallback
channel. Run by `fleet-merge` for its critical-path hold page.

**Configuration.** `FLEET_ANGELIA_URL`, `FLEET_ANGELIA_APP`,
`FLEET_ANGELIA_USER` (default `operator`) and `FLEET_ANGELIA_TOKEN_CMD`, a
command that prints the service token as its last non-blank line.

**Exit codes.**
- `0`: delivered, meaning angelia answered with a `sent` count of at least one.
- `1`: not delivered: no title on stdin, angelia not configured, no token, a
  transport or HTTP error, an unreadable answer, or a `sent` count below one.

**Writes.** One HTTP POST to angelia's send endpoint. On stdout one line,
`fleet-alarm: delivered: <status>` or `fleet-alarm: not delivered: <status>`,
where the status is a short channel status and never the token or the body.
Nothing is written to disk.

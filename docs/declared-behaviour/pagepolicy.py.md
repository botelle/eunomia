### bin/pagepolicy.py

undeclared — library module

Answers which class a page belongs to — `page`, `digest` or `log` — from the
rules in `config/pages.conf` (plan 0283), one per line, first match wins:
`class: <class> title: "<prefix>" [body: "<substring>"]`. A rule matches when
the page's title starts with the prefix and, if the rule has a `body:`, the
body contains the substring. The file is read afresh on every call, so an edit
takes effect on the next page. A title no rule matches is a `page`, and so is
every answer when the file is missing, unreadable or has a line that will not
parse (one line to stderr; it never raises) — an unclassified or unclassifiable
pager must reach the owner, never be dropped quietly. `EUNOMIA_PAGES_CONF`
points it at another file, for tests. Loaded by path by `bin/orchestrator`'s
`page_class`; not run directly.

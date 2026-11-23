### bin/fleetforge.py

undeclared — library module

The single module through which this repository talks to the forge's API:
one method per call shape (pull request, branch, commit, status, and
content lookups; comments; status posts) behind one client class, so a
second forge backend would be an added class rather than a sweep across
every caller. Every call returns a status-and-body pair and never raises;
imported by other programs, not run directly.


### bin/fleetlib.py

undeclared — library module

Shared library implementing the ledger's core locking protocol and record
contracts: paths, timestamps, session and liveness helpers, lease
read/write/validation, event emission, process-table lookups, and
change-request record handling, used by the various `fleet-*` programs.
Imported, not run directly; centralises the write-then-rename discipline
the rest of the fleet relies on for an atomic record update.


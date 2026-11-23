### bin/fleet-style-evidence

declared

**Purpose.** Produces the screenshots a style pull request carries (ADR-0025
§6): photographs the base and the head with the repository's declared command,
run from the base commit, commits the images to the pull request branch in one
commit after the code, records their hashes outside every repository, pushes,
and writes the before/after grid into the marked section of the pull request
body. Specified in `docs/style-evidence.md`.

**Exit codes.**
- `0`: `produce` completed and the body section was verified by reading it back.
- non-zero: any other outcome; the message names the step that stopped.

**Writes.** The evidence folder commit pushed to the pull request branch, the
producer's record under the fleet directory, and the marked section of the pull
request body. It creates and deletes its own simulator and holds a `sim` lease
for the run.


### bin/fleet-cloud-review

declared

**Purpose.** Sends one pull request to a Claude cloud session the owner
created by hand, so the review is billed to the cloud credit, and brings the
review back as a file. `request` refuses unless the repository is listed in
`config/cloud-review.conf`, the credit's expiry date (UTC) has not been
reached, the request counts are under their limits, and an unauthenticated
read of the mirror answers 404; it then pushes the pull request's base and
head to the mirror and messages the session. `collect` accepts the session's
branch only when its first line names the request and its diff adds
`review.md` alone. `prune` deletes a request's branches from the mirror.

**Exit codes.**
- `0`: done.
- `1`: a refusal, with the check named.
- `2`: argparse's exit on malformed arguments.
- `3`: `collect` found no review branch yet.

**Writes.**
- Branches `req/<req-id>/*` on the mirror, deleted by `prune`.
- One line per request appended to `requests.jsonl`, and one review file per
  collected request, under `cloud-review/` in the fleet directory.
- Never the forge: no review, no comment, no status.
- A temporary clone, removed on every path. It touches no shared checkout,
  pin or worktree.


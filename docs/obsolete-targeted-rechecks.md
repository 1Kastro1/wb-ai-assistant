# Obsolete automatic targeted rechecks (pending acceptance)

The first fairness update is separate from changing queue records. This
maintenance slice conservatively retires automatic single-draft checks for
already-published responses, or older revisions when the newer draft has no
pending/technical/repair flags and its content quality flag passed. It
does not certify newer evidence. It leaves current unpublished questions and
reviews with outstanding checks alone, including pending confirmation. It also leaves
manual requests, repairs, streaming jobs, cross-store mismatches, missing
records, unknown/multi-draft shapes and running jobs alone.

The worker processes at most 50 candidates once per minute between
completed dispatch slices, under the existing maintenance lock. PostgreSQL
skip-locked reads and a fresh exact-state check protect concurrent edits.
A retired job retains its original payload, revision, attempts, progress
and history with an explicit cancellation reason, not a successful verdict.
No drafts, review status, quality, policy, account settings, model or
publication decisions are changed. There is no direct marketplace request.

CI uses synthetic SQLite/PostgreSQL cases. Rollout requires successful
regression checks, the normal verified backup and a comparison of actual
queue counts and latency. This is not a physical merge of pending checks.
Further work requires inspecting current-rule applicability and measuring
model and SQL cost; do not mark the remaining backlog verified by status.

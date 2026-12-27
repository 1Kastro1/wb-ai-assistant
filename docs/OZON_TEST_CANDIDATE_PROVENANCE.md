# Ozon candidate provenance (phase 1 only)

Disabled unless `WB_OZON_TEST_CANDIDATE_ONLY=I_EXPLICITLY_AUTHORIZE_ONE_TEST_CANDIDATE`.
This mode **does not authorize publishing**, does not add a publication endpoint,
and does not change V1 canary, publication, or verification rules. Activation
requires a separately reviewed deployment; never turn on real publication.

On every participating process the explicitly configured `WB_RELEASE_SHA` must
be the deployed full commit, `WB_OZON_TEST_CANDIDATE_SINCE` a UTC timestamp,
and `WB_OZON_TEST_CANDIDATE_MODELS` a JSON map of exact configured local-model
names to externally verified digest and commercial-compatible license
(Apache-2.0/MIT; Qwen2.5:3B is denied). Local Ollama manifests are checked
before and after generation. No model is downloaded or switched.

The first new Ozon receipt dated after both the configured cutoff and the sync
process's own initialization may consume the one private database slot. The
receipt must be newly inserted from provider synchronization, not manually
constructed or reconstructed from existing drafts. The slot is permanently
withheld if absence of a seller reply, the complete ordinary review, account or
disarmed flags cannot be established at that first receipt. This deliberately
conservative first-attempt diagnostic does not automatically rotate to another
buyer. A restart can reduce eligible receipts. All publication markets must be
explicitly false, global publication false, TEST true, V1 and editorial mode
off, assistant enabled and REAL_PUBLISH false.

An atomic ledger records only hashed receipt/connection/context, immutable
canonical answer, exact actual local Ollama request and response fingerprints
and draft/revision/model identity. The first generation attempt consumes the
slot before inference, even if it later fails. Only the first actual ordinary candidate request is pinned before invocation,
after a fresh short read of disarmed mode and the exact durable mode epoch.
Supported TEST/editorial/publication, safe-mode and assistant switches advance the epoch on
relevant changes, including changes reverted during inference; ordinary
scheduler timestamps do not. This does not hold DB locks across inference.
A changed epoch, even with currently restored flags, withholds provenance.
Raw administrator SQL or a mixed-version deployment is not supported.
A later retry or repair cannot seal even when it produces a valid answer.
The requested and returned model tags must match; before/after manifest
checks are local attestation, not cryptographic proof of model execution.
A successful first ordinary model candidate can be sealed while owner checks remain pending, but never when it
was replaced, locally transformed, repaired, hybrid, template-authored, or
editorial. The seal is not a quality verdict; existing owner checks and normal
draft status are unchanged. Auto-learning is blocked only for the one enrolled
receipt; other ordinary learning is not altered. Deleting its draft or review,
or retrying/rechecking, cannot recreate enrollment. The backend and worker
share an independent atomic, fsynced one-shot fence in DATA, distinct from
PostgreSQL storage; it survives database-only restores and permanently blocks
re-claiming/re-sealing. The POSIX directory-fsync requirement fails closed on
unsupported platforms. SQLite restore additionally tombstones the database
slot and preserves both old and restored receipt hashes for no-learning. Before
any administrator PostgreSQL restore, disable phase1 and stop both services;
a whole-volume restore/removal of the independent fence cannot be made safe
by this database-only design. Do not reactivate or reset after restore.
There is deliberately no reset path.

No code in phase 1 reads this ledger to authorize any marketplace write.
At final seal, the original context is compared to a fresh independent committed
read-only PostgreSQL repeatable-read / SQLite read transaction; caller ORM
identities cannot supply stale rules or facts. This is snapshot evidence only.
The diagnostic `source_matches_snapshot` is a hash comparison of caller
snapshots only, which may be stale. It cannot certify current identity, facts,
model or rule proof; no existing publication code uses it. It is not an
editorial proof or a provider preflight. A subsequent phase must acquire
the complete current independent checks, local owner approval and exact
provider readback under a separate narrowly scoped one-shot design.

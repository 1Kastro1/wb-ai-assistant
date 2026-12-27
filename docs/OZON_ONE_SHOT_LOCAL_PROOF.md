# Ozon one-shot, phase 2a — local proof and consent ONLY

Default is off. This phase implements **no provider transport, publication
reservation, publication action or worker job**. It cannot send a reply.
Ordinary backend/worker keep REAL_PUBLISH off, TEST on and global/all market
publication disabled. The phase-1 enrollment stays off until a future complete,
reviewed phase-2b implementation is in the same exact release. Do not edit or
recreate the one-time receipt or DATA fences to make an older draft eligible.

The additional opt-in is the blank-default WB_OZON_TEST_APPROVAL_ONLY and its
exact value I_EXPLICITLY_AUTHORIZE_LOCAL_PROOF_AND_OWNER_INTENT. The phase-1
configuration, exact release/cutoff/model/credential/receipt hashes and external
fences must already match. Do not enable this on a real host for phase 2a alone.

Proof-only CLI (no IDs, one sealed receipt): python -m app.ozon_one_shot_proof verify.
It first waits for the ordinary unchanged draft to be fully ready and independently
re-runs all current model rule groups in check-only mode. Only the exact planned
local Ollama messages/schema and matching model identities are allowed in scope;
no repair, generation, cache reuse, learning or provider call. Both model
manifest checks and the fresh DB re-read must match. A real distinct configured
supervisor is required if the existing predicate requires it; different model
names pointing to the same attested digest are HOLD. Same-family or
missing supervisor is accurately labeled as not distinct, **never** independent
model clearance. A failure stays HOLD and does not retry automatically.
The ordinary draft and publication state are unchanged; private proof stores
only evidence and hashes. Each completed proof is anchored by an exclusive,
fsynced hash marker in DATA before DB commit; modified or rewound DB contents
without that exact marker are HOLD. The local proof expires after 30 minutes at most.

Owner-only GET and CSRF-protected POST routes under /review-library/ozon-one-shot
display only the one exact candidate after complete checks. Owner explicitly
acknowledges the exact review/body/revision/current proof and the displayed
Ozon store name, masked Client-ID suffix and stable nonsecret store code, all
bound to the approval. Approval is a
private local intent for at most 15 minutes (no send). Withdrawal remains local
and irreversible. One fsynced exclusive DATA marker binds the intent hash
before DB commit; another records revocation. A separate durable denial fence permanently
invalidates prior consent on ordinary service startup/restart (including feature
disable/re-enable) or an authenticated off-status observation. A previous local
consent is still withdrawable with the exact intent hash while off. No proof
text or fresh approval is returned in that state. DATA fence failure additionally
latches denial in the normal process and in a separate private DB row: future
execution must hold until persistent denial is verified, including any DB restore.
If both DB and DATA fail or are rewound together, this module cannot prove
that an old approval is current. The future isolated executor must require
fresh positive authority from the running normal backend bound to its current
boot and a durable current-consent attestation, not merely absence of a deny
marker. There is intentionally no execution consumer in phase 2a.
An unreadable, malformed or missing owner-intent marker with a prior DB
row is uncertainty, not absence. The current process irreversibly enters
HOLD; a generic denial fence and private DB tombstone are best-effort persisted.
A read failure with no confirmed prior evidence also holds the current process
without inventing a permanent unused-installation marker. Off status may show the
prior withdrawal handle only after the actual marker matches the DB record.
Ordinary app availability is unchanged. A crash or database-only restore
cannot create a second intent. Missing/conflicting marker is HOLD. Restoring
both DB and DATA fences together is not supported.

Future phase 2b must use a separate short-lived isolated runtime, and independently
review fresh phase-1 source/phase-2a proof/mode/account/actor/expiry/intent/fences,
strict provider no-existing-answer preflight, exact one-use consume and accepted
comment-ID readback. The current patch intentionally contains none of those
send mechanisms and must not be used to authorize ordinary publication.

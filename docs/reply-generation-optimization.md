# Reply generation optimization

The existing VerifiedReplyText / VerifiedReplyContext library remains the sole
durable template library. Existing owner templates, legacy fallback lookup,
manual edits, store scope, publication settings and quality threshold remain in
place. No additional inference service, database, external AI or browser robot.

## First slice (pending acceptance)

- Extend the existing audited no-claims positive vocabulary only for complete,
  unqualified praise. Retain the current applicability and unknown-rule gates.
  Pending linked context and genuine supplemental complaints cannot use that route.
- Require complete single-message context for the existing equivalent groups.
  Prefer indexed durable proof before reading old cache buckets. Do not learn
  incomplete context, incomplete rule checks or explicit supervisor objections.
  Keep all prior texts and proofs; no mass backfill or automatic deletion.
- Do not construct unused deterministic alternatives when the first preparation
  already selects a suitable library or local template. Explicit regeneration
  and ordinary complex-case behavior remain unchanged.
- Compact generation JSON and remove only identical whole rules/fact records and
  the duplicate copy of the complete buyer message. Do not cut buyer clauses or
  weaken the separate complete policy/evidence verifier. The existing bounded
  exact-input check cache includes full sections, identity and context-check
  requirements; delivery evidence keys are unchanged to avoid a mass recheck.
- In Analytics / Speed and reliability, report the final saved check method for
  the measured store sample: library, exact cache, local checks, model,
  unconfirmed and unknown. This is not a request count, verified first-pass
  rate or publication statistic.

## Consolidated update (pending acceptance)

CI must pass the backend, PostgreSQL and frontend tests. On the existing VPS
compare a representative local-only sample before/after, with no marketplace
writes: prompt tokens, actual model calls, queue age, p50/p95 generation/check
latency, review coverage, manual correction and critical false approvals.
Report the sample and distinguish deterministic/synthetic checks from live
generation accuracy. Do not promise a speedup percentage before measurement.
Review additional equivalent negative phrases and product-specific scenarios
one at a time; no fuzzy similarity may inherit an approval. Learn confirmed
owner corrections through the existing library and recheck path; never train
on unverified edits or autonomously change owner rules. More advanced
first-pass/repair metrics, minion scheduling changes and alternative models
remain separate measured changes.


## Included refinements

- The existing whole-message praise and equivalent complaint vocabularies
  cover additional unqualified recommendations, weak/no-scent reports and
  explicit reports of no result. Similar, mixed, qualified or incomplete
  messages cannot inherit a proof. Product identity, rating, store, current
  facts and rule checks still determine applicability; technical, protected
  and compatibility questions retain the existing evidence paths.
- Use the existing saved draft as an owner-edit candidate. Only an independently
  current full check can admit an ordinary corrected answer to the library.
  Exact locally certified positive wording may be learned immediately. No new
  automatic recheck is scheduled merely because a person edited a draft; the
  existing explicit recheck and background workflow retain their own consent.
  Owner/staff edit counters stay separate. No model training or policy edits.
- Minions and archive checks prefer the complete matching saved proof before
  library lookup, preserve an exact verified draft, and do not invent zero-time
  generation metrics for template rechecks. Existing continuation, fresh
  review fairness, retry limits, publication gates and manual edits stay intact.
- Existing Ollama settings already retain the primary runner for 15 minutes
  with one loaded model and one parallel request. No RAM increase, new model,
  timeout increase, server or runtime setting changes.
- Analytics adds mean preparation time, measured Ollama requests and repeated
  generation requests, reported input-token and model-loading measurements,
  share of initially selected texts accepted without rewriting, unique
  recorded preparation outcomes in the last hour, eligible queued job age,
  and cumulative scoped owner/staff edit counters. The initially selected-text
  share is not a one-model-call success rate; model-loading time is not RAM/CPU
  utilization; a saved outcome is not a marketplace publication. New numeric
  counters start with new measurements, not historical estimates.

Read-only comparison on the VPS (use the real authorized store ID and the
existing backend container, no publication and no model inference):
`python tools/performance_probe.py --generation-metrics STORE_ID`.
Capture an aggregate baseline on the current deployment and compare equivalent
local samples after release. Existing model request logs can supplement this
snapshot. Quality requires representative human-reviewed examples in addition
to synthetic regression tests. Testing alternative models is optional and
resource-dependent: compare only already installed local models in an isolated
benchmark when CPU/RAM capacity permits; do not download or switch models as
part of this update.

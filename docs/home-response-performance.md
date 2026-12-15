# Home response and tab loading (pending acceptance)

The observed VPS has thousands of targeted rechecks. Those remain durable
jobs; displaying the dashboard must not run the expensive dispatch ordering
over all of them or serialize every result to the browser. The opt-in compact
system status response aggregates exact per-stage counts and timestamps in
SQL and returns up to 25 diagnostic tasks. The full legacy status contract
remains available. Compact diagnostics are explicitly a sample, not the
scheduler's dispatch sequence. Detailed unbounded browsing is a later,
on-demand pagination task. Queue decisions, revisions, checks, quality
thresholds and publication rights are untouched.

Home's server panel has one independent request owner, polls at 45 seconds
after completion (90 after failure), and refreshes on visibility or explicit
request without overlapping its own reads. Activity uses its own 60-second
poller with failure backoff and same-key request coalescing. PostgreSQL
compact status and chart snapshots share identical reads for 10 and 20
seconds respectively; mutations invalidate the existing bounded read cache.
The dashboard's manual refresh starts panel refreshes independently.
Reviews/questions request their primary lists immediately; auxiliary
statistics cannot keep the section behind a global skeleton after that list
finishes. Old section errors and result callbacks are ignored.

Acceptance: compare authorized full versus compact counts on SQLite and
PostgreSQL, large-backlog payload bounds and store isolation, browser
navigation under a delayed auxiliary request, and the real VPS's endpoint
p50/p95 before/after. No real marketplace writes in tests.

Further steps (not implemented here): measure PostgreSQL EXPLAIN on
representative aggregate/review-filter queries; add indexes only for measured
plans; provide true on-demand paginated diagnostic history; reduce notification
and job polling work; prioritize primary resources in other tabs; defer heavy
analytics/voice/catalog work and split large client modules only after regression
tests. Measure actual API latency, queue age and CPU saturation before tuning
the model or increasing hardware. Avoid adding services to this constrained VPS.

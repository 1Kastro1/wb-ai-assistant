# Workspace latency and on-demand job history (pending acceptance)

The compact Home overview remains the periodic source of exact aggregate queue
counts, not the complete dispatcher state. Full active and terminal history is
available on demand via a separate bounded metadata page (25 by default, up to
50). Only an authenticated owner can request the all-store view; members stay
within their selected store. No raw job result, review body, proof, model prompt,
token or free-form job error is serialized by this page. History pagination
does not change jobs and can shift as the queue changes.

Owner diagnostics includes a bounded 15-minute process-local window with at
most 256 measurements per fixed GET route. P50/P95, maximum and error counts
measure server request handling through response formation, not network or
browser rendering. Query parameters and user identifiers are never stored.
The window resets when API restarts. There is no additional database table,
network service, export or periodic monitoring request. Queue resource
diagnostics uses a single aggregate scan instead of three.

Acceptance: verify member scope, exact counts, pagination and payload exclusion;
verify diagnostic route allowlist, bounded memory and owner permission; compare
actual VPS request p50/p95 and queue age after deployment. Existing model and
worker CPU are unchanged. Use read-only query plans and observed latency before
adding production indexes or adjusting Ollama/minion concurrency.

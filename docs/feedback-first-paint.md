# Feedback first paint (pending production acceptance)

The global loading CSS previously hid the entire review/question workspace
while the primary list request was pending. A healthy release gate does not
measure authenticated page latency. Preserve the feedback headings, filters,
current matching cards and explicit progress/error states while the list loads.
Never render a feedback workspace before its saved user/store view is restored.
Do not present an unknown total as zero while the first list is pending.

On entry, give the feedback list the first request slot. Start auxiliary
status/statistics reads after it settles without making the visible list wait
for them. If the section was left, do not start its old auxiliary reads. The
existing job poller no longer wakes immediately on feedback entry/filter
changes and does not start a new poll while a feedback list is loading.
Individual operation polling, existing scope checks, draft editing, server
authorization, publication and verification remain unchanged.

This is a UI/request-order correction, not proof of faster database queries.
Measure actual /reviews/page and /questions/page p50/p95 in owner diagnostics
with enough samples, then inspect plans on the production database before
changing indexes, rule checks or worker CPU. Synthetic tests cover delayed and
failed primary reads, abandoned sections and actual CSS visibility in Chromium.

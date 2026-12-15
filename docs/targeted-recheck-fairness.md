# Targeted background recheck fairness (pending acceptance)

A large backlog of distinct per-revision automatic rechecks is not evidence
of duplicate work or successful verification. Keep every current job and
its revision, store scope, retry limits, group checkpoints and approval state.
Do not collapse individual checks into a technical scan: protected and question
drafts, confirmed repairs and explicit manual checks need different handling.

This first slice gives ordinary targeted rechecks a logical scheduling lane.
After a targeted slice, overdue imports, publication reconciliation and
other store generation/verification workers can take turns within the
existing one-minute rotation window. When no eligible peer waits, the
archive proceeds immediately. Once the window expires, the old targeted
queue competes normally. Manual checks and confirmed repairs are excluded
from this lane. No model request is interrupted, no timeout increased, and
no database row is deleted or approved. Scheduling does not guarantee a
wall-clock SLA because one existing model request may take several minutes.

Regression cases run on isolated SQLite and PostgreSQL and simulate a
large distinct-revision backlog, expired rotation, peer backoff and manual
and repair exclusions. Production acceptance requires measured queue age,
actual model timings, and inspection of all store pipelines; no marketplace
writes during test. Further work: inspect status/quality mismatch at its
producer, review obsolete-job retirement with concurrency tests, and measure
SQL/prompt costs before changing checks or physically merging queues.

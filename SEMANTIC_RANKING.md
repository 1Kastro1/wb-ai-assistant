# Optional semantic candidate ranking

Disabled by default. Existing RapidFuzz order is retained when the model is
missing, disabled, busy, or fails. Only an already scoped candidate bucket
is reordered; no additional candidates, approvals, or publication rights
are created. Maximum 32 candidates, 2000 characters per text, one encoder
thread and one concurrent call per process.

The experiment measured 12/18 versus 9/18 top-1 matches and 686.8 MiB peak
process RSS on GitHub Actions, not on the VPS. This is a small synthetic
evaluation. Do not enable on the VPS without measuring available RAM,
latency, and verifying model provenance and cache integrity.

Optional dependency: fastembed==0.9.1, installed separately from the
normal application requirements. Use a pre-provisioned local model cache
for sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2.
Set WB_SEMANTIC_RANKING=1 and WB_SEMANTIC_CACHE to the local cache directory
only in a dedicated test environment. Set HF_HUB_OFFLINE=1 and
TRANSFORMERS_OFFLINE=1 and deny network egress for offline testing.
No automatic model installation or database migration is introduced.
The tests use a fake encoder. This step does not implement persistent
pgvector storage or automated manufacturer knowledge ingestion.

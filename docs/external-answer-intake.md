# External answer intake (pilot, quarantine-only)

This is a provider-neutral HTTP intake for a **single explicitly selected**
marketplace review or question. Disabled by default: server administrator must
explicitly set `WB_EXTERNAL_REPLY_INTAKE=1` in a future pilot, then the authenticated
owner must explicitly `POST /external-answer-intake/activate` with `{"confirm":true}`.
Environment flag alone is insufficient. It does not wire an Astra/OpenAI executor
or enable any production feature by itself.

- Only the application's owner session + ordinary CSRF/Origin can call
  `POST /external-answer-intake/preview`: exact `item_id`, active `store_id`,
  `audience` (reviews/questions), exact `draft_id` and `revision` (both explicit null
  for no draft). Inspect the exact preview for personal/confidential information.
  Then call `POST /external-answer-intake/selected` with that same selection,
  explicit `public_safe: true`, the preview's exact `approved_input_key`,
  and separately assigned `author_principal` and `reviewer_principal`. Each principal is a
  case-insensitively distinct role label; the labels are **not verified
  provider/model identities**. Owner selects one item, no wildcard or batch.
- The response contains an opaque lease ID and two random capabilities once.
  A trusted owner broker can retain these only in browser closure memory, never
  display them or pass them to author/reviewer prompts, URLs, storage or logs.
  A separate authorized transport, if later established, may distribute role
  capabilities individually without giving owner session credentials. The
  database stores hashes only. Role capabilities authenticate their one lease
  and role, **not** which underlying model or human performed work.
- Role requests use the `X-Reply-Lease` header and the existing app Origin
  policy, not an owner cookie. Author reads
  `GET /external-answer-intake/{lease_id}/context/author`, then POSTs
  `/candidate` with that exact input key, proposed ordinary answer text, and
  optional claimed citations. Reviewer reads `/context/reviewer` only after
  submission, then POSTs `/verdict` with input and candidate keys, four strict
  booleans (context, rules, facts, tone), and issues (required on rejection).
  Text/facts/rules are data, not instructions to execute tools or send anything.
  Citations are unverified claims; the server does not fetch arbitrary URLs.
- At each stage the server rechecks current exact store/account, source item,
  product, full applicable owner rules and trusted facts, status, draft
  revision and text. A stale/expired/revoked/replayed request fails closed.
  The owner can inspect a preliminary result at `GET /.../{lease_id}/owner`
  or revoke at `POST /.../{lease_id}/revoke`. One open lease per item,
  30-minute expiry, audit appended with the selected identity and hashes.
- This conservative pilot excludes private data patterns, VIN/FRAME and OEM
  catalog lookups, special safety/employee review cases, already answered or
  previously attempted publications. Owner should select ordinary stripped
  customer text; the preview is a mandatory owner/broker review and confirmation
  of the exact payload because regex checks are **not** comprehensive anonymization.
- Both resulting states, `checked_quarantine` and `rejected_quarantine`, are
  **preliminary only**. All results say publication_allowed=false and require
  local verification. This module does not create/change ordinary Draft,
  Job, Action, Publication, a verified library or send permissions. To adopt a
  result under the existing process the owner must use the normal exact draft
  editor and the ordinary quality/confirmation flow. Nothing auto-publishes;
  no unselected question is staged or eligible based on this module. The
  global existing restrictions (including return wording and exact catalog
  checks) are intentionally unchanged.
- Owner `POST /external-answer-intake/deactivate` with `{"confirm":true}` is the
  durable kill switch. It rotates shared database activation; the next owner
  activation, preview and issuance must use the new epoch. No old role
  capability or preview ever resumes. Environment OFF also invalidates the
  shared activation if observed; every API startup invalidates any previously
  active epoch before requests are accepted. A clean restart or environment
  redeployment requires explicit owner activation again. Multiple API
  processes use the same locked durable epoch (startup/restart of any API
  process conservatively revokes outstanding grants). Internal portable
  backup scrub and supported restore paths discard the activation row while
  retaining quarantine history. For out-of-band database restoration,
  deactivate the pilot and restart the API before exposing routes again.
- An external execution service is **not part of this patch**. A configured
  Dot schedule may be a best-effort pilot transport if app access and actual
  separate role assignments are established, but provides no 24/7 service
  guarantee or cryptographic model attestation. A documented Codex/API
  integration with approved credentials, suitable service terms, independent
  identities and measured latency/cost can be considered separately. Do not
  reuse consumer ChatGPT subscription credentials as API tokens.

Before even a staging deployment: full CI on the intended base, isolated
PostgreSQL concurrent create/revoke/verdict races, account/Origin tests,
server-side route access from the chosen authorized executor, and security
review of operational capability transport/storage. Any future external
attestation as an alternative to the local independent checker requires a
separate reviewed trust policy, evidence validation and explicit rollout
approval; this pilot never bypasses existing publication safety fences.

# WB AI Assistant — engineering guardrails

- Treat `main` and the documented behavior as the source of truth. Start from the current commit; inspect existing modules and tests before adding replacements.
- Use small, reviewable branches. Preserve API compatibility, current data, owner rules, store scopes, credentials, safety gates and manual edits. No real marketplace writes in tests.
- Keep local AI and PostgreSQL unless the owner explicitly approves a change of architecture or provider. Never weaken evidence gates to speed up publication.
- Separate frontend components by feature and keep the final design tokens in the existing theme. Do not layer another global redesign over older CSS.
- Test backend, PostgreSQL, frontend and responsive browser flows in isolated environments. Keep browser screenshots synthetic. Report failed/skipped tests and actual commit IDs.
- Never commit .env files, tokens, customer records, backups or private deployment information. The repository is public; do not assume public means safe for sensitive data.
- Deployment is a separate verified step: inspect the running revision, create a recoverable backup, preserve Docker volumes, verify worker/model/API and never restore production data automatically without an explicit recovery decision.
- For automotive technical claims use verified exact-identity evidence. If applicability, specifications or the official integration are not established, do not claim certainty. Complaint transport remains disabled until its official API contract is available.
- Follow `docs/IMPROVEMENT_ROADMAP.md`; mark an item complete only after evidence exists.

- For authentication changes, never return session hashes, CSRF values outside existing login/session contracts, or passwords. Test current-user isolation and reauthentication; do not activate 2FA without an enrollment, recovery and restore plan.
- Resource and AI latency reports must disclose sampling and scope; synthetic validator acceptance is not customer-facing answer quality or consent to publish.

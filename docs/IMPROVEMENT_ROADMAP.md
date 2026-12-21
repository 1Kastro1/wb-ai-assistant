# Improvement roadmap

Baseline: main at 4d08131 (2026-12-12). The existing application is a working product, not a rewrite candidate. Changes should be staged and tested. This file tracks scope; a checkbox means implementation and acceptance, not merely a proposal.

## Foundation PR
- [ ] Verify revision-aware release health, build-before-switch, worker readiness and guarded image-only rollback in a disposable VPS-like environment.
- [ ] Verify bounded login throttling, explicit publication permission label, mobile section selector, bounded filter cache, lazy panels and home operational priority.
- [ ] Run PostgreSQL 17 regression, desktop/mobile viewport checks and inspect screenshots. Resolve regressions before merge.
- [ ] Install the reviewed updater and verify actual deployment revision on VPS.

## Security and operations
- [ ] Run secret scan across history in a trusted environment; rotate exposed credentials if any. Review private repository migration with owner, CI budget and deploy access.
- [ ] Add owner 2FA with recovery codes, session revocation, per-store role/access tests, trusted proxy rate limits and durable rate limiting before scaling API processes.
- [ ] Set up a separate encrypted off-site backup with more than one recovery point and exercise isolated restore. Measure RPO/RTO.
- [ ] Add structured redacted logs, request/queue/model latency and resource metrics. Alert on queue age, failed publications, disk exhaustion and stale backup. Do not expose private diagnostics through public health endpoints.
- [ ] Automate dependency, container and secret scans; address real advisories after verification. Do not upgrade everything blindly.

## UI and architecture
- [ ] Establish screenshot baselines at 390, 768, 1366 and 1920 px. Compare every main page and important modal, keyboard focus, contrast and dense/comfortable modes.
- [ ] Consolidate CSS progressively into a single token system and shared buttons, cards, tables, dialogs, status chips and form controls; preserve responsive layout. Add dark theme after parity and contrast checks.
- [ ] Move page state into typed feature hooks; migrate sections to dedicated routes incrementally with deep links and backwards-compatible navigation.
- [ ] Split FastAPI routers and service boundaries by domain while preserving routes, permissions, transactional semantics and regression tests.
- [ ] Improve review/question workbench: clear per-item evidence, current pipeline stage and actionable blocking reason; no invented counters. Optimize list scan and keyboard navigation.

## AI, data and throughput
- [ ] Establish VPS baseline: CPU/RAM, model latency p50/p95, generation throughput, queue age and first-pass quality, SQL latency and DB size. Use anonymized/synthetic benchmark data.
- [ ] Improve existing model routing and rule/template reuse. Benchmark independently verified answers by task and risk. Only tune Ollama concurrency/context after measuring RAM and speed; never lower safety gates.
- [ ] Evaluate actual Ollama generation separately from deterministic validators, including negative reviews, ambiguous fitment, oils/coolants and multi-claim questions. Track false approvals as critical.
- [ ] Improve scheduling fairness and error recovery with interruption and uncertain-write tests; reconcile remote state before repeat publication. Preserve explicit owner consent.
- [ ] Profile PostgreSQL queries with representative data and EXPLAIN; add measured indexes/preaggregations, retention and full-text search only where justified. Test pgvector offline before any production change.
- [ ] Improve analytics with period/store comparisons, problem products, publication success and actual measured processing times.

## Catalog and complaints
- [ ] Add official PDF manufacturer document adapters: size/time limits, exact product identity, quotes/page references, evidence freshness and tests against ambiguous specifications.
- [ ] Expand verified vehicle manuals and brands, and use licensed original VIN/Frame/OEM catalogs when available. Keep Uniqom cross-reference matching tied to exact OEM and own listing.
- [ ] Preserve draft-only complaints until a documented official submission/reconciliation method exists. Never invent endpoints or bypass the marketplace's access controls.

Acceptance: no real publication during testing, no data loss, no accidental changes to store settings, and measured improvements rather than unsupported performance claims.

## Second implementation slice (pending CI)
- [ ] Accept personal session summary/revoke-other-sessions with current-password confirmation, store/user isolation and CSRF regression. 2FA and durable distributed rate limiting remain separate tasks.
- [ ] Accept revision-bound worker heartbeat, owner-only data-volume/API-container metrics, due-queue age and p50/p95 per-phase generation measurements. API container resource data must not be presented as Ollama or VPS-wide usage.
- [ ] Run the synthetic direct-Ollama benchmark on a dedicated model instance, manually inspect generated answers and compare repeatable latency before changing production model settings. Full pipeline generation evaluation remains a separate requirement.
- [ ] Merge this slice only after its foundation PR passes review; validate both together before installing the updater on VPS.

## Сбой планового импорта: автоматическое восстановление

Плановая загрузка товаров, отзывов и вопросов после штатных коротких попыток пережидает временный сбой ещё до трёх раз: 15, 30 и 60 минут. Отложенное задание не занимает обработчик, не дублирует импорт этого же магазина и не блокирует другие магазины. После длинной паузы чтение стартует с начала: старые курсоры могли устареть, уже записанные строки сохраняются. Остановка расписания или отключение магазина отменяет отложенный проход. Отказ доступа завершает плановый импорт без лишних повторов; временная ошибка не создаёт критического уведомления до исчерпания восстановления. Канал Telegram, если уже подключён, обрабатывает критические события отдельно от резервирования и индексации.

Это не переотправляет ответы покупателям. После неоднозначной отправки действует отдельная сверка, без повторной записи на основании пустого ответа API. Права, пороги публикации и режимы не меняются.

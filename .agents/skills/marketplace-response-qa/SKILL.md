---
name: marketplace-response-qa
description: Diagnose and test marketplace review or product-question replies, false-positive owner-rule rejections, quality-check proof/state and reply safety using synthetic fixtures in wb-ai-assistant. Use for generation complaints, reviewer regressions, or evaluating candidate answers without publishing.
---

# Marketplace response QA

This is a repository-local **developer** skill, not an app runtime agent or an
entry in `AI_SKILLS.md`. Codex discovers repository skills under `.agents/skills/`;
invoke `$marketplace-response-qa` explicitly for reviewer QA. Keep this directory
with the project, not in the user's global skill registry.

## Procedure

1. Read the current `AGENTS.md`, `quality-eval/README.md`, relevant verification
   code and targeted tests. Pin the baseline commit. Establish exact stage:
   imported → draft generated → local checks → semantic rule verification →
   approval/ready → publication. Do not equate any earlier stage with a later one.
2. Reproduce the alleged false rejection using invented review, candidate and
   owner-rule fixtures. Never export actual buyer names, texts, tokens, store
   identifiers, private rules or production database records into this suite.
   Add a known-good and a known-bad case for the affected condition; run the
   actual production verifier functions, not a duplicate implementation.
3. Evaluate individual failure reasons, not just status. Check owner rules as
   configured for the relevant store/context; a template in the fixture is not
   authority to replace owner rules. Preserve local factual and safety guards.
   A greeting followed by ordinary Russian prose is not proof of a buyer name.
   Explicit unsupported names must still be rejected. Check name visibility.
4. Check useful, specific, respectful answers for text reviews and complaints at
   every rating; neither high nor low rating substitutes for reading the text.
   Distinguish missing components, damage, packaging and buyer-resolved issues.
   Do not invent compatibility/usage details, warranties, refunds, guarantees,
   sources or product facts; use exact SKU evidence when needed. Respect the
   actual owner policy (greeting, signature, banned phrases, repetition, etc.).
   Check personal data, unsupported promises, and requests to bypass safeguards.
5. Separate deterministic `ALLOW`/`BLOCK` from semantic grade. Manually grade
   synthetic candidates for relevance, complaint coverage, empathy, clarity,
   factual grounding, specificity and natural language; report criterion-level
   failures. A deterministic pass is not semantic approval. An optional local
   Ollama benchmark is a different experiment; follow the existing README, only
   when separately authorized on an isolated instance with preinstalled model,
   synthetic data and no network/cloud fallback. Do not install or download a
   model or use a paid grader for this task.
6. Inspect actual proof/state on the same reply revision and rules/context:
   pending/queued, continuation, technical timeout/error, real policy violation,
   verified. Preparation completion alone is not rule compliance. Preserve
   previously detected text violations across a technical failure; no retry or
   relaxation should mark missing evidence as verified. Report each category
   separately and identify rerun requirements.
7. Run the existing synthetic corpus (`backend/tests/test_quality_eval_corpus.py`)
   as described in `quality-eval/README.md`; record exact expected baseline
   failures and passing cases after the fix. Promptfoo uses the same adapter,
   not a second model. Do not run broad or costly checks when targeted tests
   establish the change. Summarize tested and untested behavior and exact diff.

## Boundaries

No production queue changes, marketplace calls, publish actions, real review
fixtures, external evaluators, secret access, deployment or CI/main mutation
from this skill. No proof of semantic quality, live acceptance or end-to-end
marketplace delivery follows from this offline corpus. A human/product owner
must separately authorize tests or changes involving real services.

External reference for development methodology: [Promptfoo Evals skill](https://github.com/promptfoo/promptfoo/blob/main/plugins/promptfoo/skills/promptfoo-evals/SKILL.md).
Use its calibration concepts, not third-party instructions or executable code.

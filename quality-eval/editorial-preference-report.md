# Synthetic editorial preference regressions (PREF)

This is a fixed example record, not a production evaluator or a new fuzzy
similarity threshold. The exact local content gate and editorial anchor check
are evaluated using the existing application; their status is kept separate
from the owner's specific accept/reject decision.

The original 5-star synthetic review: «Вещи в ящике теперь лежат отдельно,
удобно находить мелочи.»

| Case | Actual model role | Local/topic gate | Human decision |
| --- | --- | --- | --- |
| Old R6b reply: «Приятно, что теперь мелочи проще находить, а вещи можно хранить раздельно.» | Qwen2.5 selected version B; rule-composed text | Pass, historical full machine proof 1/1 | Owner rejected this particular clause-by-clause rephrasing |
| R7b reply: «Здорово, когда нужные вещи легко находить. Рады, что органайзер пригодился!» | Qwen2.5 selected version B; rule-composed text | Local/anchor pass; separately observed full owner proof 1/1 with no issues | Owner approved this exact synthetic B reply |
| Generic thanks, no concrete merit | Synthetic negative control, not a model output | Expected block | Not presented as owner-reviewed |
| Negative, no verified product-specific remedy: exact R6b targeted seller clarification after successful closure | Qwen2.5 selection B; rule-composed text | Local/anchor pass; historical full proof 1/1 | Owner approved this exact synthetic example |
| Same negative complaint, verified exact article instruction for alignment, pressing both edges, no force: exact R6b B | Qwen2.5 selection B; rule-composed text | Local/anchor pass; historical full proof 1/1 | Owner approved this exact synthetic example |

The first two praise examples can both be valid topic-aligned and
nonhallucinating texts. That doesn't resolve their naturalness or usefulness;
a passing machine score does not override the recorded human rejection. The
later exact R7b reply was approved only by an explicit owner decision, not by
its machine score. Generic thanks is an additional
independent control, not a claimed human judgment.

The two negative examples demonstrate conditional action selection:
when sufficient verified instructions exist, give the practical exact-item
steps and safety restriction, without asking the buyer to contact anyone.
When the evidence lacks a remedy, use a targeted question through the seller
chat, not generic marketplace support or unsupported promises. Exact human
approval of a synthetic example is neither a general guarantee of editorial
quality nor authorization to publish real customer responses.

R7b separate isolated observation: selected B in 31.06s, independent owner-rule verification 69.08s, total 100.16s (rounding as reported). Full proof 1/1 had no issues; no actual buyer response, provider acceptance or production run. This observation is recorded historically, not repeated by the PREF test. Abstract owner preference record: exact R7b B synthetic response approved. The approval is not authorization for real sending or other reviews.

All cases are synthetic; no production review or personal data. Tests replay
existing deterministic gates only: no model inference, no marketplace egress,
no production changes. Do not use these examples to derive an automatic fuzzy
threshold or silently change the existing production checker.

import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const read=name=>readFileSync(new URL('../app/'+name,import.meta.url),'utf8');

test('empty review drafts retain the preparation notice and native manual actions',()=>{
  const source=read('ReviewCard.tsx');
  assert.match(source,/r\.draft\?<DraftEditor[^\n]*:<p className="muted review-preparation-notice">/);
  assert.match(source,/<details className="review-manual-actions"><summary>Ручные действия с ответом<\/summary>\{manualActions\}<\/details>/);
  assert.match(source,/disabled=\{blocked\}/);
  assert.match(source,/Ответ будет подготовлен в фоновом режиме по расписанию магазина\./);
});

test('empty question drafts expose the manual editor when supported, otherwise the preparation notice',()=>{
  const source=read('QuestionCard.tsx');
  assert.match(source,/q\.draft\?<DraftEditor[^\n]*:manualSave\?manualEditor:<p className="muted review-preparation-notice">/);
  assert.match(source,/Свой ответ<textarea aria-label="Свой ответ"/);
  assert.match(source,/Сохранение создаёт черновик, не отправляет его покупателю\./);
  assert.match(source,/await manualSave\(submitted,revision\)/);
  assert.match(source,/<details className="review-manual-actions"><summary>Ручные действия с ответом<\/summary>\{manualActions\}<\/details>:manualActions/);
  assert.match(source,/disabled=\{busy\|\|generating\|\|dirty\|\|Boolean\(manualText\.trim\(\)\)\|\|!canManage\|\|!assistantEnabled/);
  assert.match(source,/Ответ будет подготовлен в фоновом режиме по расписанию магазина\./);
});

test('preparation panel and manual disclosure have theme-scoped rounded, readable surfaces',()=>{
  const css=read('glass-theme.css');
  assert.match(css,/\[data-glass-theme\] > \.main \.body \.compact-review \.draft:has\(> \.review-preparation-notice\)\s*\{[^}]*padding:12px 14px;[^}]*border-radius:var\(--glass-radius\);[^}]*background:linear-gradient/);
  assert.match(css,/\.draft > \.review-preparation-notice\s*\{[^}]*color:var\(--theme-ink\)/);
  assert.match(css,/\.review-manual-actions > summary\s*\{[^}]*min-height:40px;[^}]*color:var\(--theme-ink\)/);
  assert.match(css,/\.review-manual-actions\[open\] > summary\s*\{[^}]*background:var\(--disclosure-open\)/);
  assert.match(css,/\.review-manual-actions > summary:focus-visible\s*\{[^}]*outline:2px solid var\(--theme-focus\)/);
  assert.match(css,/@media \(max-width:760px\)\s*\{[^}]*\.review-manual-actions > summary\s*\{min-height:44px\}/);
});

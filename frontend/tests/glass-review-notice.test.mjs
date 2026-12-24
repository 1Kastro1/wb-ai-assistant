import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const read=name=>readFileSync(new URL('../app/'+name,import.meta.url),'utf8');

test('only empty review and question drafts render the preparation notice beside native manual actions',()=>{
  for (const [component,entity] of [['ReviewCard.tsx','r'],['QuestionCard.tsx','q']]) {
    const source=read(component);
    assert.match(source,new RegExp(entity+'\\.draft\\?<DraftEditor[^\\n]*:<'+'p className="muted review-preparation-notice">'));
    assert.match(source,/<details className="review-manual-actions"><summary>Ручные действия с ответом<\/summary>\{manualActions\}<\/details>/);
    assert.match(source,/disabled=\{(?:blocked|busy\|\|generating\|\|dirty\|\|!canManage\|\|!assistantEnabled)\}/);
    assert.match(source,/Ответ будет подготовлен в фоновом режиме по расписанию магазина\./);
  }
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

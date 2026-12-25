import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const read=name=>readFileSync(new URL('../app/'+name,import.meta.url),'utf8');

test('both feedback pages retain one shared server-owned preparation panel',()=>{
 const page=read('page.tsx'), panel=read('BatchDraftPanel.tsx');
 assert.equal((page.match(/<BatchDraftPanel\b/g)||[]).length,2);
 assert.match(page,/<BatchDraftPanel kind="questions"/);
 assert.match(panel,/batchProgress\(job\)/);
 assert.match(panel,/batchWaitReason\(job,jobs,clock\)/);
 assert.match(panel,/role="status" aria-live="polite"/);
 assert.match(panel,/aria-label="Прогресс подготовки"/);
 assert.match(panel,/active&&canManage/);
 assert.match(panel,/onClick=\{onCancel\}/);
 assert.match(panel,/onClick=\{onReview\}/);
 assert.match(panel,/Сохранено ответов/);
 assert.match(panel,/Подробности задания <AppIcon name="chevron"\/>/);
 assert.match(panel,/Ошибки и случаи для проверки/);
});

test('batch card uses each current glass palette and accessible motion/disclosures',()=>{
 const css=read('glass-workspace-sections.css').split('/* Batch preparation lives')[1];
 assert.ok(css);
 for(const token of ['--theme-paper','--theme-ink','--theme-muted','--theme-accent','--theme-warn-bg','--theme-warn','--theme-ok-bg','--theme-ok','--theme-focus','--glass-radius']) assert.ok(css.includes('var('+token+')'),token);
 assert.match(css,/\.batch-draft-panel\.batch-workspace/);
 assert.match(css,/progress::-webkit-progress-value/);
 assert.match(css,/progress::-moz-progress-bar/);
 assert.match(css,/summary::-webkit-details-marker/);
 assert.match(css,/summary::before.*summary::after/);
 assert.match(css,/focus-visible/);
 assert.match(css,/min-height:44px/);
 assert.match(css,/prefers-reduced-motion:reduce/);
 assert.match(css,/data-glass-motion=off/);
});

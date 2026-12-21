import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const read=p=>readFileSync(new URL('../app/'+p,import.meta.url),'utf8');

test('search is in the topbar while filters and bulk tools stay with the queue',()=>{
 const page=read('page.tsx'),bench=read('ReviewWorkbench.tsx');
 const controls=page.slice(page.indexOf('hasError={Boolean(reviewLoadError)} controls={'),page.indexOf(' onToggle={id=>setSelected'));
 assert.match(page,/reviewTools=\{page===\x27Отзывы\x27/);
 assert.match(page,/search:[^\n]+aria-label="Поиск по отзывам"/);
 assert.doesNotMatch(controls,/aria-label="Поиск по отзывам"/);
 assert.match(controls,/<ReviewFilters/);
 assert.match(controls,/<FeedbackActions/);
 assert.match(bench,/className="workbench-tools">\{controls\}/);
 assert.match(bench,/className="workbench-detail-content" data-pointer-swap=\{pointerSwap\}>\{renderDetail\(active\)\}/);
});
test('only pointer-opened notification preview animates, and only with motion enabled',()=>{
 const header=read('WorkspaceTopbar.tsx'),css=read('workspace-interaction.css');
 assert.match(header,/setPointerOpen\(event.detail>0\)/);
 assert.match(header,/pointerOpen\?"notification-popover-anchor motion-from-trigger"/);
 assert.match(header,/e.key==='Escape'.+trigger.current\?\.focus\(\)/);
 assert.match(css,/@media \(prefers-reduced-motion:no-preference\)/);
 assert.match(css,/html:not\(\[data-motion=off\]\)[^\r\n]+\.notification-popover-anchor\.motion-from-trigger/);
});

test('compact review tools re-use existing role gates, native picker and save state',()=>{
 const page=read('page.tsx'), header=read('WorkspaceTopbar.tsx'), editor=read('DraftEditor.tsx'), css=read('review-compact.css');
 assert.match(page,/reviewSections=\{page==='Отзывы'&&activeStore.provider==='wb'&&canManageStore/);
 assert.match(page,/sectionPicker:<WorkspaceSectionPicker/);
 assert.match(page,/onChange=\{event=>chooseWorkspaceStore\(event.target.value\)\}/);
 assert.match(header,/aria-label="Статусы и действия"/);
 assert.match(editor,/data-save-status=\{state.status\}/);
 assert.match(editor,/state.status==='saving'\?'Сохраняем…':compact&&state.status==='saved'\?'Сохранено'/);
 assert.match(css,/@media\(min-width:761px\) and \(prefers-reduced-motion:no-preference\)/);
 assert.match(css,/html:not\(\[data-motion=off\]\)[^\r\n]+data-pointer-swap=true/);
});

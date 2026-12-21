import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const read=p=>readFileSync(new URL('../app/'+p,import.meta.url),'utf8');

test('search and bulk tools live with the review queue, not its selected response',()=>{
 const page=read('page.tsx'),bench=read('ReviewWorkbench.tsx');
 const controls=page.slice(page.indexOf('hasError={Boolean(reviewLoadError)} controls={'),page.indexOf(' onToggle={id=>setSelected'));
 assert.match(controls,/aria-label="Поиск по отзывам"/);
 assert.match(controls,/<ReviewFilters/);
 assert.match(controls,/<FeedbackActions/);
 assert.match(bench,/className="workbench-tools">\{controls\}/);
 assert.match(bench,/className="workbench-detail-content">\{renderDetail\(active\)\}/);
});
test('only pointer-opened notification preview animates, and only with motion enabled',()=>{
 const header=read('WorkspaceTopbar.tsx'),css=read('workspace-interaction.css');
 assert.match(header,/setPointerOpen\(event.detail>0\)/);
 assert.match(header,/pointerOpen\?"notification-popover-anchor motion-from-trigger"/);
 assert.match(header,/e.key==='Escape'.+trigger.current\?\.focus\(\)/);
 assert.match(css,/@media \(prefers-reduced-motion:no-preference\)/);
 assert.match(css,/html:not\(\[data-motion=off\]\)[^\r\n]+\.notification-popover-anchor\.motion-from-trigger/);
});

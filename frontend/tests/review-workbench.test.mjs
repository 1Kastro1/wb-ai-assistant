
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const read=p=>readFileSync(new URL('../app/'+p,import.meta.url),'utf8');

test('navigation keeps each existing route, grouped for desktop and mobile',()=>{
  const shell=read('AppSidebar.tsx'), page=read('page.tsx');
  const current=[...page.match(/^const nav = (.+);$/m)[1].matchAll(/\['[^']+', '([^']+)'\]/g)].map(m=>m[1]).sort();
  const declared=[...shell.slice(shell.indexOf('const groups='),shell.indexOf('as const;')).matchAll(/\['([^']+)',\[([^\]]+)\]\]/g)].flatMap(m=>[...m[2].matchAll(/'([^']+)'/g)].map(v=>v[1])).sort();
  assert.deepEqual(declared,current);
  assert.match(shell,/<optgroup/);
  assert.match(shell,/visibleWorkspaceNav[^\n]*role==='owner'/);
});

test('open review and select for bulk operations are not the same state',()=>{
  const bench=read('ReviewWorkbench.tsx'), page=read('page.tsx'), card=read('ReviewCard.tsx');
  assert.match(bench,/useState<string\|null>\(null\)/);
  assert.match(bench,/checked=\{selected\.includes\(review\.id\)\}/);
  assert.match(bench,/disabled=\{!canManage\|\|review\.is_answered\}/);
  assert.match(bench,/onClick=\{event=>open\(review\.id,event.detail>0\)\}/);
  assert.match(page,/<ReviewWorkbench key=\{stores\.active\}/);
  assert.match(page,/<ReviewCard key=\{r\.id\} detail/);
  assert.match(card,/await flusher\.current\?\.\(\);await publish\?\.\(\)/);
});

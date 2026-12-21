import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const read=p=>readFileSync(new URL('../app/'+p,import.meta.url),'utf8');

test('each non-home workspace route has its own guide without changing route names',()=>{
 const page=read('page.tsx'), guide=read('WorkspaceSectionGuide.tsx');
 const nav=page.match(/^const nav = (.+);$/m)?.[1];
 assert(nav);
 const sections=[...nav.matchAll(/\['[^']+', '([^']+)'\]/g)].map(m=>m[1]);
 assert.equal(sections.length,13);
 assert.deepEqual(sections.filter(name=>name!=='Главная'&&!guide.includes("'"+name+"':")),[]);
 assert.match(page,/<WorkspaceSectionGuide page=\{page\}\/>/);
 assert.doesNotMatch(guide,/\b(fetch|api|onClick)\b/);
});
test('refreshed top panel uses the actual selected store without replacing existing actions',()=>{
 const page=read('page.tsx'),top=read('WorkspaceTopbar.tsx');
 assert.match(page,/<WorkspaceTopbar page=\{page\} activeStore=\{stores.active\}/);
 assert.match(top,/stores\?\.find\(store=>store.id===activeStore\)/);
 assert.match(top,/Выбран: \{selectedStore.name\}/);
 assert.match(top,/onClick=\{onApproval\}/);
 assert.match(top,/onClick=\{onTeam\}/);
 assert.match(top,/aria-haspopup="dialog"/);
});
test('new surface rules are attached to the existing final theme and owned shell',()=>{
 const css=read('experience.css');
 const style=css.slice(css.indexOf('/* Workspace refinement:'));
 assert.match(style,/\.shell\.experience-shell\.workspace-design>/);
 for(const key of ['Ассистент','Отзывы','Вопросы','Товары','Аналитика','Сторнирование штрафов','Библиотека ответов','AI Skills','История действий','Уведомления','Память','Настройки']){
  assert.ok(style.includes('[data-section="'+key+'"]'),key);
 }
 assert.match(style,/workspace-mobile-navigation select/);
 assert.match(css,/prefers-reduced-motion:reduce/);
});
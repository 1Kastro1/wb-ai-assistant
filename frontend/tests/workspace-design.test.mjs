import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const read=p=>readFileSync(new URL('../app/'+p,import.meta.url),'utf8');

test('workspace keeps all 13 routes without repetitive introductory banners',()=>{
 const page=read('page.tsx');
 const nav=page.match(/^const nav = (.+);$/m)?.[1];
 assert(nav);
 const sections=[...nav.matchAll(/\['[^']+', '([^']+)'\]/g)].map(m=>m[1]);
 assert.equal(sections.length,13);
 assert.equal(new Set(sections).size,13);
 assert.doesNotMatch(page,/<WorkspaceSectionGuide\b/);
 assert.match(page,/Подготовка ответов выключена/);
 assert.match(page,/sectionError/);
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
test('products expose only cross-catalog upload and uploaded catalog management in the disclosure',()=>{
 const page=read('page.tsx'),upload=read('CrossCatalogUploads.tsx');
 assert.match(page,/<CrossCatalogUploads key=\{'cross-catalog:'\+stores.active\}/);
 assert.doesNotMatch(page,/<(?:ProductKnowledgeOverview|CrossCatalog)\b/);
 assert.match(upload,/owner&&<CatalogUpload/);
 assert.match(upload,/\/fitment\/catalogs/);
 assert.match(upload,/\/enabled/);
 assert.doesNotMatch(upload,/fitment\/(?:internet|uniqom|questions)|products\/knowledge/);
});

test('catalog search is beside sorting and stale workspace loads cannot overwrite a new product result',()=>{
 const page=read('page.tsx'),library=read('ProductLibrary.tsx');
 assert.match(page,/<ProductLibrary[^\n]+search=\{<div className="catalog-inline-search">/);
 assert.equal((page.match(/aria-label="Поиск товаров, в том числе по артикулу производителя"/g)||[]).length,1);
 assert.match(library,/<\/select><\/label>\{search\}<div className="segmented"/);
 assert.match(page,/productRequest===productSearchRequest\.current&&productScope===visibleScope\.current/);
 assert.match(page,/useState\('name'\)/);
});

test('glass account menu opens above a reserved shelf without changing layout on toggle',()=>{
 const sidebar=read('AppSidebar.tsx'),css=read('glass-shell.css');
 assert.match(sidebar,/profile\.current\.dataset\.placement='above'/);
 assert.match(css,/padding-top:var\(--account-shelf\);padding-bottom:0/);
 assert.match(css,/\.profile-options \{\n box-sizing:border-box;position:absolute;inset:2px 0 auto/);
});

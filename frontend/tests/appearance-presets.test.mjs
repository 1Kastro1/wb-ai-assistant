import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const read=p=>readFileSync(new URL('../app/'+p,import.meta.url),'utf8');

test('appearance is a local account-scoped preference and does not remount the workspace',()=>{
 const pref=read('AppearanceSettings.tsx'),page=read('page.tsx');
 assert.match(pref,/workspace-appearance:'\+encodeURIComponent\(id\)/);
 assert.match(pref,/localStorage.getItem\(key\(accountId\)\)/);
 assert.match(pref,/localStorage.setItem\(key\(accountId\),next\)/);
 assert.match(pref,/saved.accountId===accountId\?saved.value:'current'/);
 assert.doesNotMatch(pref,/\bfetch\s*\(|\bapi\s*\(/);
 assert.match(page,/useWorkspaceAppearance\(currentUser.id\)/);
 assert.match(page,/data-appearance=\{appearance\}/);
 assert.doesNotMatch(page,/key=\{appearance\}/);
});

test('theme controls are personal and preserve the existing complaint gate',()=>{
 const pref=read('AppearanceSettings.tsx'),top=read('WorkspaceTopbar.tsx'),page=read('page.tsx'),css=read('appearance-presets.css');
 for(const [id,title] of [['current','Текущий'],['lavender','Лаванда'],['mint','Мята'],['graphite','Графит'],['studio','Студия']])assert.match(pref,new RegExp("id:'"+id+"',title:'"+title+"'"));
 assert.match(pref,/type="radio" name="workspace-appearance"/);
 assert.match(page,/reviewSections=\{page==='Отзывы'&&activeStore.provider==='wb'&&canManageStore/);
 assert.match(top,/onClick=\{onAppearance\}/);
 assert.match(css,/\[data-appearance=mint\]>\.sidebar/);
 assert.match(css,/\[data-appearance=graphite\] \.workbench-inbox \{grid-column:2/);
 assert.match(css,/prefers-reduced-motion:reduce/);
});

test('quick navigation reuses role-filtered workspace links, not mutations',()=>{
 const palette=read('WorkspaceCommandPalette.tsx'),side=read('AppSidebar.tsx'),page=read('page.tsx');
 assert.match(palette,/visibleWorkspaceNav\(nav,role\)/);
 assert.match(side,/export const visibleWorkspaceNav=.*role==='owner'/);
 assert.match(page,/onSelect=\{chooseWorkspacePage\}/);
 assert.doesNotMatch(palette,/\b(fetch|api)\s*\(/);
});

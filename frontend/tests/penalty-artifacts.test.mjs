import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const read=name=>readFileSync(new URL('../app/'+name,import.meta.url),'utf8');

test('penalty artifacts are scoped to owner and the selected WB store',()=>{
 const page=read('page.tsx'),side=read('AppSidebar.tsx'),ui=read('PenaltyArtifacts.tsx');
 assert.match(page,/currentUser\.role==='owner'&&activeStore\.provider==='wb'&&activeStore\.id\?<PenaltyArtifacts key=\{activeStore\.id\}/);
 assert.match(side,/\['Библиотека ответов','AI Skills','Артефакты'\]/);
 assert.match(ui,/store_id:storeId,report_sha256:report\.report_sha256,nm_id:row\.nm_id,measurement_id:row\.measurement_id/);
 assert.match(ui,/reviewed&&!!dateFrom&&!!dateTo/);
 assert.match(ui,/Черновик · не отправлен/);
 assert.match(ui,/Сторно подтверждается только ответом WB и финансовым отчётом/);
 assert.doesNotMatch(ui,/\/actions\/publish|\/complaints\/submit|document\.cookie|localStorage/);
});

test('artifact section wraps fields and confines wide tables to a scroller',()=>{
 const css=read('penalty-artifacts.css');
 assert.match(css,/\.penalty-table\{[^}]*overflow-x:auto/);
 assert.match(css,/\.penalty-fields\{[^}]*repeat\(2,minmax\(0,1fr\)\)/);
 assert.match(css,/@media\(max-width:600px\)\{\.penalty-fields\{grid-template-columns:minmax\(0,1fr\)/);
});


test('only the Artifacts navigation item carries an accessible coming-soon marker',()=>{
 const side=read('AppSidebar.tsx');
 assert.match(side,/data-coming-soon=\{name==='Артефакты'\?true:undefined\}/);
 assert.match(side,/aria-label=\{name==='Артефакты'\?'Артефакты — Скоро \(в разработке\)'/);
 assert.match(side,/\{name==='Артефакты'&&<span className="nav-coming-soon" aria-hidden="true"><span>Скоро<\/span><\/span>\}/);
 assert.match(side,/onClick=\{\(\)=>onPage\(name\)\}/);
});
test('coming-soon marker pulses without layout changes and supports compact and reduced-motion modes',()=>{
 const css=read('penalty-artifacts.css');
 assert.match(css,/\.nav-coming-soon\{[^}]*flex:0 0 auto[^}]*white-space:nowrap/);
 assert.match(css,/\.nav-coming-soon::before\{[^}]*animation:artifact-coming-soon-pulse 2\.6s ease-in-out infinite/);
 assert.match(css,/@media\(min-width:901px\)\{[\s\S]*?\.sidebar\.is-collapsed nav \.nav-coming-soon\{[\s\S]*?position:absolute;top:6px;right:5px/);
 assert.match(css,/html\[data-motion=off\][^\n]*\.nav-coming-soon::before\{animation:none\}/);
 assert.match(css,/@media\(prefers-reduced-motion:reduce\)\{\s*[^{}]*\.nav-coming-soon::before\{animation:none\}/);
});

import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const read=name=>readFileSync(new URL('../app/'+name,import.meta.url),'utf8');

test('penalty artifacts are scoped to owner and the selected WB store',()=>{
 const page=read('page.tsx'),side=read('AppSidebar.tsx'),ui=read('PenaltyArtifacts.tsx');
 assert.match(page,/currentUser\.role==='owner'&&activeStore\.provider==='wb'&&activeStore\.id\?<PenaltyArtifacts key=\{activeStore\.id\}/);
 assert.match(side,/\['Библиотека ответов','AI Skills','Сторнирование штрафов'\]/);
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


test('only the penalty reversal navigation item carries an accessible coming-soon marker',()=>{
 const side=read('AppSidebar.tsx');
 assert.match(side,/data-coming-soon=\{name==='Сторнирование штрафов'\?true:undefined\}/);
 assert.match(side,/aria-label=\{name==='Сторнирование штрафов'\?'Сторнирование штрафов — Скоро \(в разработке\)'/);
 assert.match(side,/\{name==='Сторнирование штрафов'&&<span className="nav-coming-soon" aria-hidden="true"><span className="nav-coming-soon-pill"><span className="nav-coming-soon-text">Скоро<\/span><\/span><\/span>\}/);
 assert.match(side,/onClick=\{\(\)=>onPage\(name\)\}/);
});
test('green coming-soon soft pulse expands its outline and gently dims readable text',()=>{
 const css=read('penalty-artifacts.css');
 assert.match(css,/button\[data-coming-soon\]>\.nav-coming-soon\{[^}]*width:max-content;min-width:max-content[^}]*padding:7px 9px/);
 assert.match(css,/\.nav-coming-soon-pill\{[^}]*background:linear-gradient\(135deg,#d9fbe6,#a7f3c5\)/);
 assert.match(css,/\.nav-coming-soon-pill::after,[\s\S]*?\.penalty-planned-badge::after\{[^}]*animation:penalty-soft-ring 2\.4s ease-out infinite/);
 assert.match(css,/\.nav-coming-soon-text\{[^}]*animation:penalty-soft-word 2\.4s ease-in-out infinite/);
 assert.match(css,/@keyframes penalty-soft-ring\{[\s\S]*?transform:scale\(1\)[\s\S]*?transform:scale\(1\.23,1\.48\);opacity:0/);
 assert.match(css,/@keyframes penalty-soft-word\{[\s\S]*?50%\{opacity:\.76\}/);
 assert.match(css,/\.sidebar\.is-collapsed nav button\[data-coming-soon\]>\.nav-coming-soon\{\s*position:absolute;top:3px;right:3px/);
 assert.match(css,/html\[data-motion=off\][^\n]*\.nav-coming-soon-pill::after,\nhtml\[data-motion=off\][^\n]*\.nav-coming-soon-text\{animation:none\}/);
 assert.match(css,/@media\(prefers-reduced-motion:reduce\)\{\s*[^{}]*\.nav-coming-soon-pill::after,[^{}]*\.nav-coming-soon-text\{animation:none\}/);
 assert.match(css,/\.penalty-section-switch \.penalty-planned-text\{animation:penalty-soft-word 2\.4s ease-in-out infinite/);
 assert.match(read('PenaltyArtifacts.tsx'),/<span className="penalty-planned-badge"><span className="penalty-planned-text">Скоро<\/span><\/span>/);
});

test('penalty reversal is a standalone financial section directly after analytics',()=>{
 const page=read('page.tsx'),side=read('AppSidebar.tsx'),icon=read('AppIcon.tsx'),ui=read('PenaltyArtifacts.tsx');
 assert.match(page,/\['▥', 'Аналитика'\], \['▣', 'Сторнирование штрафов'\]/);
 assert.match(page,/page === 'Сторнирование штрафов' &&/);
 assert.match(icon,/'Сторнирование штрафов':/);
 assert.doesNotMatch(page+side+icon,/'Артефакты'/);
 assert.doesNotMatch(ui,/АРТЕФАКТЫ · WILDBERRIES/);
 assert.match(read('workspace-data.mjs'),/data\.page==='Артефакты'\?'Сторнирование штрафов'/);
});
test('manual preparation and automation preview are separate without losing form state',()=>{
 const ui=read('PenaltyArtifacts.tsx'),css=read('penalty-artifacts.css');
 assert.match(ui,/aria-controls="penalty-manual" onClick=\{\(\)=>setTab\('manual'\)\}/);
 assert.match(ui,/aria-controls="penalty-automation" onClick=\{\(\)=>setTab\('automation'\)\}/);
 assert.match(ui,/id="penalty-manual" className="penalty-panel" hidden=\{tab!=='manual'\}/);
 assert.match(ui,/id="penalty-automation" className="penalty-panel" hidden=\{tab!=='automation'\}/);
 assert.match(ui,/Сейчас автоматический мониторинг не запущен, настройки ещё недоступны/);
 const planned=ui.split('id="penalty-automation"')[1];
 assert.doesNotMatch(planned,/type="checkbox"|api\(|apiArtifactDownload\(/);
 assert.match(css,/\.penalty-panel\[hidden\]\{display:none\}/);
 assert.match(css,/nav button\[data-coming-soon\] \.nav-copy\{\s*min-width:0;white-space:normal;overflow-wrap:anywhere/);
});

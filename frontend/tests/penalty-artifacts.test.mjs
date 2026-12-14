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
test('green coming-soon pill scales the whole label and dot inside a reserved width',()=>{
 const css=read('penalty-artifacts.css');
 assert.match(css,/button\[data-coming-soon\]>\.nav-coming-soon\{[^}]*flex:0 0 auto[^}]*width:max-content;min-width:max-content[^}]*white-space:nowrap/);
 assert.match(css,/\.nav-coming-soon-pill\{[^}]*background:linear-gradient\(135deg,#d9fbe6,#a7f3c5\)[^}]*animation:penalty-coming-soon-breathe 1\.8s ease-in-out infinite/);
 assert.match(css,/\.nav-coming-soon-pill::before\{[^}]*background:#168d50/);
 assert.match(css,/@keyframes penalty-coming-soon-breathe\{[\s\S]*?transform:scale\(1\)[\s\S]*?transform:scale\(1\.14\)/);
 assert.match(css,/\.sidebar\.is-collapsed nav button\[data-coming-soon\]>\.nav-coming-soon\{\s*position:absolute;top:5px;right:5px/);
 assert.match(css,/html\[data-motion=off\][^\n]*\.nav-coming-soon-pill\{animation:none\}/);
 assert.match(css,/@media\(prefers-reduced-motion:reduce\)\{\s*[^{}]*\.nav-coming-soon-pill\{animation:none\}/);
 assert.match(css,/\.penalty-section-switch \.penalty-planned-badge\{[^}]*animation:penalty-coming-soon-breathe 1\.8s ease-in-out infinite/);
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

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


test('penalty reversal is available without an outdated coming-soon marker',()=>{
 const side=read('AppSidebar.tsx');
 assert.doesNotMatch(side,/Сторнирование штрафов — Скоро|name==='Сторнирование штрафов'\?' · Скоро/);
 assert.doesNotMatch(side,/data-coming-soon=|className="nav-coming-soon"/);
 assert.match(side,/aria-label=\{navLabel\(name\)\}/);
 assert.match(side,/onClick=\{\(\)=>\{if\(mobileOpen\)setMobileOpen\(false\);onPage\(name\)\}\}/);
});
test('coming-soon marker pulses without layout changes and supports compact and reduced-motion modes',()=>{
 const css=read('penalty-artifacts.css');
 assert.match(css,/\.nav-coming-soon\{[^}]*flex:0 0 auto[^}]*width:auto[^}]*min-width:max-content[^}]*white-space:nowrap/);
 assert.match(css,/\.nav-coming-soon\{[^}]*color:var\(--soon-ink,#c8f3d9\);background:var\(--soon-bg,#254936\)/);
 assert.match(css,/\.nav-coming-soon::after\{[^}]*animation:nav-soon-ring 3s ease-in-out infinite/);
 assert.match(css,/\.nav-coming-soon>span\{[^}]*animation:none/);
 assert.match(css,/@media\(min-width:901px\)\{[\s\S]*?\.sidebar\.is-collapsed nav button\[data-coming-soon\] \.nav-coming-soon\{[\s\S]*?position:absolute;top:6px;right:5px/);
 assert.match(css,/html\[data-motion=off\][^\n]*\.nav-coming-soon::after,\n[^\n]*\.nav-coming-soon>span\{animation:none\}/);
 assert.match(css,/@media\(prefers-reduced-motion:reduce\)\{\s*[^{}]*\.nav-coming-soon::after,\s*[^{}]*\.nav-coming-soon>span\{animation:none\}/);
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
 assert.match(ui,/onPrepare=\{addEvidence\}/);
 assert.match(ui,/aria-controls="penalty-automation"/);
 assert.match(ui,/id="penalty-manual" className="penalty-panel" hidden=\{tab!=='manual'\}/);
 assert.match(ui,/id="penalty-automation" className="penalty-panel" hidden=\{tab!=='automation'\}/);
 assert.match(ui,/В WB ничего не отправлено/);
 assert.match(ui,/<DimensionMonitor key=.*storeId=\{storeId\} connected=\{connectionConfigured\} onPrepare=\{\(\)=>addEvidence\(financeFocus\)\}/);
 assert.match(ui,/<FbsMonitor key=.*storeId=\{storeId\} connected=\{connectionConfigured\} check=\{connectionChecks\?\.fbs\}\/>/);
 const connection=read('PenaltyConnection.tsx');
 assert.match(connection,/type="password"/);
 assert.match(connection,/disconnect:true/);
 assert.doesNotMatch(connection,/use_existing|Использовать токен магазина/);
 assert.match(ui,/connected=\{connectionConfigured\}/);
 assert.doesNotMatch(connection,/localStorage|sessionStorage|console\./);
 const monitor=read('FbsMonitor.tsx');
 assert.match(monitor,/\/fbs-monitor\//);
 assert.doesNotMatch(monitor,/\/actions\/publish|\/complaints\/submit|\/telegram/);
 assert.match(ui,/<PenaltyJournal key=\{storeId\}/);
 assert.doesNotMatch(ui,/aria-controls="penalty-manual"/);
 assert.match(css,/\.penalty-panel\[hidden\]\{display:none\}/);
 assert.match(css,/nav button\[data-coming-soon\] \.nav-copy\{\s*min-width:0;white-space:normal;overflow-wrap:anywhere/);
});

test('connection separates local save from fresh provider readback and collapses technical detail',()=>{
 const con=read('PenaltyConnection.tsx'),ui=read('PenaltyArtifacts.tsx'),dim=read('DimensionMonitor.tsx'),fbs=read('FbsMonitor.tsx');
 assert.match(con,/Отдельный токен сохранён/);
 assert.match(con,/Чтение подтверждено/);
 assert.match(con,/pending_pages:/);assert.match(con,/token_or_scope:/);assert.match(con,/rate_limit:/);assert.match(con,/stale:/);
 assert.match(con,/Последняя проверка:/);
 assert.match(con,/editor\.current\.open=false/);
 assert.match(ui,/useEffect\(\(\)=>\{if\(tab==='automation'\).*scrollIntoView/);
 assert.match(dim,/snapshot&&focusCase&&/);
 assert.match(fbs,/penalty-monitor-row/);assert.doesNotMatch(ui,/Ручная сверка удержаний FBS/);
});

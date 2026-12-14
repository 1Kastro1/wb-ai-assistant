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

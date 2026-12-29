import test from 'node:test';
import assert from 'node:assert/strict';
import {caseReportSections,caseReportCsv,csvCell,caseFilename} from '../app/penalty-case-report.mjs';
const finance={amount:'123.45',reversal:'100.10',remaining:'23.35',status:'partial',source:'WB measurement-penalties',checked_at:'2026-12-29',snapshot_status:'ok',period:{dateFrom:'2026-11-29',dateTo:'2026-12-29'},observation:{photo_count:2,measurement_status:'canceled'}};
const row={kind:'dimensions',id:'case',nm_id:'123',measurement_id:'456',status:'response_manual',financial:finance,case_details:{source_rows:[2,3],source_row_count:5,operator_evidence:'=HYPERLINK("bad")'},response_history:[{response_at:'2026-12-27',result:'clarification'},{response_at:'2026-12-29',result:'accepted'}]};
const flatten=row=>caseReportSections(row).flatMap(group=>group.rows);
test('expanded report contains exact remaining and source, measurement, chronological history',()=>{
 const fields=flatten(row);
 assert.equal(fields.find(x=>x.label==='Остаток').value,'23,35 ₽');
 assert.equal(fields.find(x=>x.label==='Период отчёта').value,'2026-11-29 — 2026-12-29');
 assert.equal(fields.find(x=>x.label==='Строки замера в выбранном отчёте').value,'2, 3 (показано 2 из 5)');
 assert.deepEqual(fields.filter(x=>/^Ответ \d/.test(x.label)).map(x=>x.value),['2026-12-27 — Запрошено уточнение','2026-12-29 — Принято']);
 assert.equal(fields.find(x=>x.label==='Фото указано в WB (количество)').value,'2');
});
test('archive never includes current financial observation or totals; missing fields explicit',()=>{
 const archived=flatten({...row,archived:true});assert.equal(archived.find(x=>x.label==='Начислено').value,'Не подтверждено');
 assert(!archived.some(x=>x.label==='Фото указано в WB (количество)'));
 assert.equal(flatten({kind:'fbs',status:'queued',case_details:{source_charge:'99.30'}}).find(x=>x.label==='Остаток').value,'Не подтверждено');
});
test('CSV report is local export, safely quoted and spreadsheet formula-neutralized',()=>{
 const csv=caseReportCsv(row);assert(csv.startsWith('\ufeff'));assert(csv.includes('Сформированный отчёт по данным Ассистента'));
 assert(csv.includes("'=HYPERLINK"));assert(csv.includes('""bad""'));
 for(const cell of ['=1+1','+1','-1',' @x','\t=1','\r\n+one','\ufeff=1','\u200b=1'])assert(csvCell(cell).startsWith('"\''));
 assert.equal(csvCell('тест;"важно"'),'"тест;""важно"""');
 assert.equal(caseFilename(row),'assistant-appeal-123-456.csv');assert(!caseFilename({id:'../../'}).includes('/'));
});

import {test} from 'node:test';
import assert from 'node:assert/strict';
import {assess,FEE,FIN,SCAN} from '../app/fbs-deduction.mjs';
const store='TEST',f=[store,'r01','0001','001','WB-0001',FEE,'99,30','Не сторнирован'],s=[store,'001','WB-0001','FBS','МГТ','СЦ','2026-12-01T10:00:00+03:00','2026-12-03T07:00:00Z','Скан поставки WB','Тестовый акт 1','Подтверждена'];
const col=(row,n,x)=>row.map((v,i)=>i===n?x:v),tsv=(h,...r)=>[h,...r].map(x=>x.join('\t')).join('\n');
const check=(fs=[f],ss=[s])=>assess(store,tsv(FIN,...fs),tsv(SCAN,...ss));
test('exactly 48 h; exact IDs, same store; duplicate source rows are reported without a duplicate draft',()=>{
 const rows=check([f,f],[s,s]);assert.equal(rows.length,1);const [row]=rows;assert.deepEqual(row.financeRows,[2,3]);assert.deepEqual(row.scanRows,[2,3]);assert.match(row.draft,/0001/);assert.match(row.draft,/48 ч 0 мин 0 сек/);assert.match(row.draft,/Если нарушение не подтвердится/);
});
test('one second over threshold produces no draft',()=>{const [r]=check([f],[col(s,7,'2026-12-03T07:00:01Z')]);assert.equal(r.status,'По указанному скану >48 ч');assert.equal(r.draft,'')});
test('PVZ explicit item scan with source is admitted, not a missing or supply scan',()=>{
 const p=col(s,5,'ПВЗ');assert.equal(check([f],[p])[0].draft,'');assert.ok(check([f],[col(p,8,'Скан товара WB')])[0].draft);
});
for(const [title,fs,ss] of [
 ['wrong order',[f],[col(s,1,'1')]],['wrong supply',[f],[col(s,2,'OTHER')]],['unverified category',[f],[col(s,4,'СГТ')]],
 ['not FBS',[f],[col(s,3,'FBW')]],['unknown channel',[f],[col(s,5,'')]],['missing timestamp',[f],[col(s,7,'')]],
 ['timezone absent',[f],[col(s,6,'2026-12-01T10:00:00')]],['calendar invalid',[f],[col(s,6,'2026-11-31T10:00:00Z')]],
 ['window mismatch',[f],[col(s,6,'2026-11-29T10:00:00Z')]],['future/outdated rule',[f],[col(s,7,'2027-02-01T10:00:00Z')]],
 ['reversed dates',[f],[col(s,7,'2026-12-01T06:00:00Z')]],['no provenance',[f],[col(s,9,'')]],
 ['conflicting scans',[f],[s,col(s,7,'2026-12-04T07:00:00Z')]],['conflicting finance',[f,col(f,6,'111')],[s]],
 ['partial finance ID',[col(f,2,'')],[s]],['different fine',[col(f,5,'Штраф за габариты')],[s]],['no debit',[col(f,6,'-35')],[s]],
 ['missing prior reversal check',[col(f,7,'')],[s]],['already reversed',[col(f,7,'Сторнирован')],[s]],['unverified item acceptance',[f],[col(s,10,'')]],
]) test(title,()=>{assert.equal(check(fs,ss)[0].draft,'')});
test('reject mixed store in either table',()=>{assert.throws(()=>check([col(f,0,'OTHER')],[s]),/Магазин/);assert.throws(()=>check([f],[col(s,0,'OTHER')]),/Магазин/)});
test('malformed, oversize or shifted input fails',()=>{assert.throws(()=>assess(store,'x',tsv(SCAN,s)));assert.throws(()=>assess(store,'a'.repeat(256001),tsv(SCAN,s)));assert.throws(()=>check([f.slice(0,-1)]))});

test('hold every competing financial row for same order, including different report or supply',()=>{for(const duplicate of [col(f,1,'r02'),col(f,2,'0002'),col(col(f,1,'r02'),4,'WB-0002')]){const rows=check([f,duplicate],[s]);assert.equal(rows.length,2);assert.ok(rows.every(r=>!r.draft&&r.why.includes('Несколько финансовых строк')))}});

test('linked negative/correction line and ambiguous order in conflicting finance row cannot leave a draft',()=>{let rows=check([f,col(col(f,2,'0002'),6,'-99,30')],[s]);assert.ok(rows.every(r=>!r.draft)); const second=col(f,3,'002'), secondScan=col(s,1,'002'); rows=check([f,second,col(second,2,'0003')],[s,secondScan]);assert.ok(rows.every(r=>!r.draft))});

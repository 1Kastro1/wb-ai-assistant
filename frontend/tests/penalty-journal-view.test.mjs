import test from 'node:test';
import assert from 'node:assert/strict';
import {journalMatches,sortJournal,awaitingReversal,confirmedAmount} from '../app/penalty-journal-view.mjs';
test('recorded approval, sent and reflected reversal stay separate',()=>{
 const row={status:'response_manual',result:'accepted',financial:{status:'none',amount:'449.83',reversal:'0',checked_at:'2026-12-29',source:'WB measurement-penalties'}};
 assert(journalMatches(row,'sent'));assert(!journalMatches(row,'reversed'));assert(awaitingReversal(row));
 assert(!journalMatches({...row,financial:{...row.financial,source:'manual',status:'full',reversal:'449.83'}},'reversed'));
 const official={...row,financial:{...row.financial,status:'partial',reversal:'100.10'}};
 assert(journalMatches(official,'reversed'));assert(!awaitingReversal(official));
 assert(journalMatches({status:'needs_accounting_check'},'evidence'));
 assert(!journalMatches({status:'needs_evidence'},'queue'));
});
test('queue priority uses only authoritative amounts and timestamp, not guessed deadline',()=>{
 const financial={amount:'449.83',checked_at:'2026-12-29',source:'WB measurement-penalties',charged_at:'2026-12-20'};
 const rows=[{id:'a',status:'queued',financial:{amount:'1000',source:'manual'}},{id:'b',status:'queued',financial},{id:'c',status:'queued',financial:{...financial,amount:'500'}},{id:'d',status:'queued',financial:{...financial,charged_at:'2026-12-19'}}];
 assert.equal(confirmedAmount(rows[0]),null);
 assert.deepEqual(sortJournal(rows,'priority').map(r=>r.id),['c','d','b','a']);
});
test('archive is read-only history, excluded from current filters and finance',()=>{
 const row={archived:true,status:'response_manual',result:'accepted',financial:{status:'full',amount:'100',reversal:'100',checked_at:'2026-12-29',source:'WB measurement-penalties'}};
 assert(journalMatches(row,'archive'));for(const filter of ['all','queue','sent','reversed','evidence'])assert(!journalMatches(row,filter));
 assert(!awaitingReversal(row));assert.equal(confirmedAmount(row),null);
});

export const JOURNAL_FILTERS=[
 ['all','Все обращения'],['queue','Готовы в очереди'],['sent','Отправлены'],['reversed','Сторно отражено'],['evidence','Требуются данные']
];
export function journalMatches(row, filter){
 if(filter==='archive')return row.archived===true;
 if(row.archived===true)return false;
 if(filter==='all')return true;
 if(filter==='queue')return row.status==='queued';
 if(filter==='sent')return ['sent_manual','response_manual'].includes(row.status);
 if(filter==='evidence')return ['needs_evidence','needs_accounting_check'].includes(row.status);
 if(filter==='reversed')return row.financial?.source==='WB measurement-penalties'&&['full','partial'].includes(row.financial.status)&&!!row.financial.checked_at&&Number(row.financial.reversal)>0;
 return false;
}
export const journalLabel=row=>row.archived===true?'Архив подключения':({queued:'В очереди',sent_manual:'Отправлено вручную',response_manual:'Ответ получен',needs_evidence:'Нужны доказательства',needs_accounting_check:'Сверить начисление'}[row.status]||'Статус неизвестен');
export const sourceFinancial=row=>!row.archived&&row.financial?.source==='WB measurement-penalties'&&!!row.financial.checked_at;
export function confirmedAmount(row){
 const value=sourceFinancial(row)?row.financial.amount:null;
 return value!==null&&value!==undefined&&/^\d+(?:\.\d{1,2})?$/.test(String(value))?Number(value):null;
}
export function awaitingReversal(row){
 return !row.archived&&row.status==='response_manual'&&row.result==='accepted'&&!journalMatches(row,'reversed');
}
export function sortJournal(rows, sort='recent'){
 const t=row=>Date.parse(row.created_at||'')||0;
 return [...rows].sort((a,b)=>{
  if(sort==='priority'){
   const aQueue=a.status==='queued',bQueue=b.status==='queued';
   if(aQueue!==bQueue)return bQueue-aQueue;
   if(aQueue){
    const av=confirmedAmount(a),bv=confirmedAmount(b);
    if((av===null)!==(bv===null))return av===null?1:-1;
    if(av!==bv)return (bv??0)-(av??0);
    const ageA=sourceFinancial(a)?Date.parse(a.financial.charged_at||''):NaN,ageB=sourceFinancial(b)?Date.parse(b.financial.charged_at||''):NaN;
    if(Number.isFinite(ageA)&&Number.isFinite(ageB)&&ageA!==ageB)return ageA-ageB;
   }
  }
  return t(b)-t(a)||String(a.id).localeCompare(String(b.id));
 });
}

// A subtotal from accepted WB rows is not a complete period total. Never
// reconstruct either from displayed cases (deduplication and paging differ).
export function financeHeader(t,unavailable=false){
 const none={amounts:null,kind:'unknown'};
 if(unavailable||!t||!Number.isSafeInteger(t.included)||t.included<1||!Number.isSafeInteger(t.excluded)||t.excluded<0||!t.period?.dateFrom||!t.period?.dateTo||!t.checked_at)return none;
 const valid=x=>x&&[x.charged,x.reversed,x.remaining].every(v=>typeof v==='string'&&/^\d+(?:\.\d{1,2})?$/.test(v));
 const current=['complete','ok','verified'].includes(t.status);
 if(current&&t.excluded===0&&valid(t))return {amounts:t,kind:'complete'};
 return valid(t.observed)?{amounts:t.observed,kind:current?'partial':'last_snapshot'}:none;
}

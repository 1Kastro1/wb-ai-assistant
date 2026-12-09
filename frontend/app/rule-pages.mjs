// The page is only a display window. Search and duplicate detection keep the full library.
export const RULE_PAGE_SIZE=30;
export const matchesKind=(item,kind)=>!['REVIEW_RULE','QUESTION_RULE'].includes(item.kind)||item.kind===kind;

export function filterRules(items,audience,ruleState='active',scope='all',search=''){
 const query=search.toLocaleLowerCase('ru');
 return items.filter(m=>!m.duplicate_of&&matchesKind(m,audience)&&
   (ruleState==='all'||(ruleState==='active'?m.enabled:!m.enabled))&&
   (scope==='all'||(m.scope||'global').split(':')[0]===scope)&&
   String(m.text||'').toLocaleLowerCase('ru').includes(query));
}

export function rulePage(items,requested){
 const pages=Math.max(1,Math.ceil(items.length/RULE_PAGE_SIZE));
 const page=Math.min(pages-1,Math.max(0,Number.isFinite(requested)?Math.floor(requested):0));
 const start=page*RULE_PAGE_SIZE;
 return {page,pages,start:items.length?start+1:0,end:Math.min(items.length,start+RULE_PAGE_SIZE),
  items:items.slice(start,start+RULE_PAGE_SIZE),total:items.length};
}

export function locateRulePage(items,id){
 const index=items.findIndex(row=>row.id===id);
 return index<0?0:Math.floor(index/RULE_PAGE_SIZE);
}

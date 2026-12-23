import {normalizeReviewFilters} from './review-filters.mjs';
/** Load only the visible section. Keys are stable; URLs reflect current filters. */
export function workspaceResources({page='shell',settingsTab='connections',owner=false,days=0,productQuery='',productKnowledge='all',productSort='source'}={}){
 const common=[['stores','/stores'],['actions','/actions'],['assistant','/settings/assistant'],...(owner?[['security','/security']]:[])];
 const sections={
  'Ассистент':[['conversations','/conversations'],['voice','/voice/status'],['ai','/ollama'],['stats','/analytics'],['questionStats','/questions/stats']],
  // Home status and activity have their own bounded, independent pollers.
  'Главная':[],
  'Аналитика':[['stats','/analytics?days='+days],['quality','/quality-report?days='+days],['overview','/analytics/marketplaces?days='+days],...(owner?[['metrics','/generation/metrics']]:[])],
  'Отзывы':[['jobs','/jobs'],['auto','/auto-replies/status']],
  'Вопросы':[['jobs','/jobs'],['auto','/auto-replies/status'],['questionStats','/questions/stats']],
  'Товары':[['products','/products/page?limit=60&knowledge='+encodeURIComponent(productKnowledge)+'&q='+encodeURIComponent(productQuery)+(productSort==='source'?'':'&sort='+encodeURIComponent(productSort))]],
  'Память':[['memory','/memory'],['products','/products/page?limit=60&q=']],
  'Уведомления':[],
  'Настройки':({connections:[['sync','/sync/status'],['jobs','/jobs']],answers:[['search','/settings/search'],['performance','/settings/performance'],['ai','/ollama'],['voice','/voice/status']],security:[['portable','/settings/portable-sync'],['system','/system/status']],automation:[['schedule','/settings/schedule'],['auto','/auto-replies/status'],...(owner?[['library','/review-library/status']]:[])],notifications:owner?[['telegram','/settings/telegram']]:[],team:owner?[['users','/users'],['teamDashboard','/team/dashboard']]:[]})[settingsTab]||[]
 };
 return [...common,...(sections[page]||[])].filter(([key])=>owner||!['metrics','portable','search'].includes(key));
}

/** Coalesces concurrent reads, applies each result immediately, and never caches errors. */
export function createWorkspaceLoader(api,{ttl=15000,now=()=>Date.now(),maxEntries=128}={}){
 let cache=new Map(),snapshots=new Map(),generation=0;
 const limit=Math.max(1,Math.floor(maxEntries)||128);
 function trim(map,protectedEntry=()=>false){
  for(const [key,value] of map){
   if(map.size<=limit)break;
   if(!protectedEntry(value))map.delete(key);
  }
 }
 function remember(map,key,value,protectedEntry){
  map.delete(key);map.set(key,value);trim(map,protectedEntry);
 }
 return {clear(){generation++;cache=new Map();snapshots=new Map()},async load(resources,onValue,{force=false}={}){
  const epoch=generation;
  const results=await Promise.allSettled(resources.map(async([key,path])=>{
   let entry=cache.get(path);
   const previous=snapshots.get(path);
   if(!entry?.promise&&(force||!entry||now()-entry.at>ttl))entry=undefined;
   if(!entry){entry={promise:null,at:0,value:null};const record=entry;record.promise=api(path,'GET',undefined,workspaceResourceTimeout(path)).then(value=>{record.value=value;record.at=now();record.promise=null;return value}).catch(error=>{if(cache.get(path)===record)cache.delete(path);throw error});remember(cache,path,record,entry=>Boolean(entry.promise))}else{remember(cache,path,entry,entry=>Boolean(entry.promise))}
   let value;
   try{value=entry.promise?await entry.promise:entry.value}catch(error){if(previous&&epoch===generation)onValue(key,previous.value,{at:previous.at,stale:true});throw error}
   if(epoch===generation){remember(snapshots,path,{value,at:entry.at});trim(cache,entry=>Boolean(entry.promise));onValue(key,value,{at:entry.at,stale:false})}
   return value;
  }));
  return results;
 }};
}

export function workspaceResourceTimeout(path){
 return ['/analytics','/analytics/marketplaces','/system/status','/quality-report'].includes(path.split('?')[0])?60000:15000;
}

export function readViewPreferences(storage,key){
 try{const data=JSON.parse(storage?.getItem(key)||'{}');return {exists:Object.keys(data).length>0,reviewFilters:normalizeReviewFilters(data.reviewFilters),reviewLimit:Math.max(30,Math.min(100,Number(data.reviewLimit)||30)),filter:['all','positive','negative','rating_only','with_text','manual','attention','context'].includes(data.filter)?data.filter:'all',query:typeof data.query==='string'?data.query.slice(0,200):'',productQuery:typeof data.productQuery==='string'?data.productQuery.slice(0,200):'',questionQuery:typeof data.questionQuery==='string'?data.questionQuery.slice(0,200):'',questionFilter:['all','unanswered','draft','answered'].includes(data.questionFilter)?data.questionFilter:'unanswered',questionKind:typeof data.questionKind==='string'?data.questionKind.slice(0,80):'',page:data.page==='Очередь ответов'?'Отзывы':data.page==='Артефакты'?'Сторнирование штрафов':typeof data.page==='string'?data.page:'Ассистент',scroll:data.scroll&&typeof data.scroll==='object'?data.scroll:{}}}catch{return {filter:'all',query:'',productQuery:'',questionQuery:'',questionFilter:'unanswered',questionKind:'',page:'Ассистент',scroll:{}}}
}

// Restore the saved section on startup; store changes keep the current section.
export function restoredWorkspacePage(previousScope,currentPage,savedPage,allowedPages){
 return !previousScope&&allowedPages.includes(savedPage)?savedPage:currentPage;
}


/** Start the visible list first. A slow auxiliary report cannot keep its
 * section behind the full-page skeleton. Handle every rejection immediately.
 * @param {any} options
 */
export async function loadWorkspaceSection({loadPrimary,loadSupport,onSupportError=()=>{},isCurrent=()=>true}){
 if(!loadPrimary)return loadSupport();
 const primary=Promise.resolve().then(loadPrimary);
 const support=Promise.resolve().then(loadSupport);
 void support.catch(error=>{if(isCurrent())onSupportError(error)});
 return primary;
}

// A local, tab-scoped unsaved answer. No server save, no credentials or buyer
// identifiers in the storage key; the owner explicitly picks the revision.
export function manualQuestionKey(actor,store,question){
 return 'manual-question:'+JSON.stringify([String(actor),String(store),String(question)]);
}
export function readManualQuestion(storage,key){
 try{return (key&&storage?.getItem(key)||'').slice(0,5000)}catch{return ''}
}
export function writeManualQuestion(storage,key,value){
 try{if(!key||!storage)return;if(value.trim())storage.setItem(key,value.slice(0,5000));else storage.removeItem(key)}catch{}
}

// An older POST can complete after the owner has reopened this question and
// entered different local text. Clear only the exact submitted buffer.
export function clearManualQuestionIfSame(storage,key,submitted){
 try{if(!key||!storage)return true;if(storage.getItem(key)!==submitted)return false;storage.removeItem(key);return true}catch{return false}
}

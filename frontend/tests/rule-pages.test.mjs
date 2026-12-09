import test from 'node:test';
import assert from 'node:assert/strict';
import {filterRules,rulePage,locateRulePage,RULE_PAGE_SIZE} from '../app/rule-pages.mjs';

const rows=Array.from({length:85},(_,i)=>({id:String(i),text:'Синтетическое правило '+i,kind:'REVIEW_RULE',scope:'global',enabled:true}));
test('display window bounds the DOM without truncating full search',()=>{
 assert.equal(rulePage(rows,0).items.length,RULE_PAGE_SIZE);
 assert.deepEqual(rulePage(rows,2).items.map(x=>x.id),rows.slice(60).map(x=>x.id));
 assert.equal(rulePage(rows,100).page,2);
 assert.equal(rulePage(rows,-1).page,0);
 const matches=filterRules(rows,'REVIEW_RULE','active','all','правило 84');
 assert.deepEqual(matches.map(x=>x.id),['84']);
 assert.equal(rulePage(matches,2).page,0);
});
test('rules remain visible under all existing scope, state and audience filters',()=>{
 const data=[...rows,{id:'old',text:'История',kind:'GLOBAL_RULE',scope:'brand:X',enabled:false},
  {id:'question',text:'Вопрос',kind:'QUESTION_RULE',scope:'product:P',enabled:true},
  {id:'duplicate',text:'Дубликат',kind:'REVIEW_RULE',scope:'global',enabled:true,duplicate_of:'0'}];
 assert.equal(filterRules(data,'REVIEW_RULE').length,85);
 assert.deepEqual(filterRules(data,'QUESTION_RULE','archived','brand').map(x=>x.id),['old']);
 assert.deepEqual(filterRules(data,'QUESTION_RULE','active','product').map(x=>x.id),['question']);
 assert.equal(locateRulePage(rows,'84'),2);
 assert.equal(locateRulePage(rows,'missing'),0);
 assert.deepEqual(rulePage([],5),{page:0,pages:1,start:0,end:0,items:[],total:0});
});

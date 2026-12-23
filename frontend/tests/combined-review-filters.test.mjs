import {test} from 'node:test';
import assert from 'node:assert/strict';
import {emptyReviewFilters,normalizeReviewFilters,reviewFilterParams,lowRatingReviewFilters,reviewAnswerFilters,negativeProductFilters} from '../app/review-filters.mjs';
import {readViewPreferences} from '../app/workspace-data.mjs';

test('product complaints drill down by exact product and low ratings, retaining the dashboard period',()=>{
 const f=negativeProductFilters({id:'yandex:shop:123',name:'Очиститель'},30),p=reviewFilterParams(f);
 assert.equal(p.get('product_id'),'yandex:shop:123');assert.equal(p.get('days'),'30');
 assert.deepEqual(p.getAll('ratings'),['1','2','3']);assert.equal(p.has('answer_status'),false);
 assert.deepEqual(readViewPreferences({getItem:()=>JSON.stringify({reviewFilters:f})},'shop').reviewFilters,f);
 const cleared=reviewFilterParams({...f,product:null});assert(!cleared.has('product_id'));assert(!cleared.has('days'));
 assert.deepEqual(cleared.getAll('ratings'),['1','2','3']);
});

test('technical checks are separate, persistent and removable without clearing personal review',()=>{
 const f={...emptyReviewFilters(),technical:true,manual:true,brands:['KANGAROO']};
 assert.equal(reviewFilterParams(f).get('technical_only'),'true');
 assert.equal(reviewFilterParams(f).get('manual_only'),'true');
 assert.deepEqual(readViewPreferences({getItem:()=>JSON.stringify({reviewFilters:f})},'shop').reviewFilters,f);
 assert.equal(reviewFilterParams({...f,technical:false}).has('technical_only'),false);
 assert.equal(reviewFilterParams({...f,technical:false}).get('manual_only'),'true');
});

test('answer tabs retain independent filters and persist published state',()=>{
 const base={...emptyReviewFilters(),ratings:['4'],brands:['EIKOSHA'],drafts:['generated']};
 assert.equal(reviewFilterParams(reviewAnswerFilters(base)).has('answer_status'),false);
 const answered=reviewAnswerFilters(base,'answered');
 assert.equal(reviewFilterParams(answered).get('answer_status'),'answered');
 assert.deepEqual(answered.ratings,['4']);assert.deepEqual(answered.brands,['EIKOSHA']);
 assert.equal(reviewFilterParams(answered).get('draft_status'),'generated');
 const restored=readViewPreferences({getItem:()=>JSON.stringify({reviewFilters:answered})},'store-a').reviewFilters;
 assert.deepEqual(reviewAnswerFilters(restored).answers,['answered']);
});

test('removing an answer chip or resetting filters stays cleared after saving and reopening',()=>{
 for(const answer of ['unanswered','answered']){
  const selected=reviewAnswerFilters({...emptyReviewFilters(),ratings:['4'],brands:['EIKOSHA'],drafts:['generated']},answer);
  const removed=reviewAnswerFilters({...selected,answers:selected.answers.filter(value=>value!==answer)});
  assert.deepEqual(removed.answers,[]);
  assert.equal(reviewFilterParams(removed).has('answer_status'),false);
  assert.deepEqual(removed.ratings,['4']);assert.deepEqual(removed.brands,['EIKOSHA']);assert.deepEqual(removed.drafts,['generated']);
  const restored=readViewPreferences({getItem:()=>JSON.stringify({reviewFilters:removed})},'store-a').reviewFilters;
  assert.deepEqual(reviewAnswerFilters(restored).answers,[]);
  assert.deepEqual(reviewAnswerFilters(emptyReviewFilters()),emptyReviewFilters());
  assert.deepEqual(reviewAnswerFilters(selected,'all').answers,[]);
 }
 assert.deepEqual(reviewAnswerFilters({answers:['answered','unanswered']}).answers,[]);
});

test('personal review queue combines low ratings, saved drafts and no seller reply',()=>{
 const f=lowRatingReviewFilters(),p=reviewFilterParams(f);
 assert.deepEqual(p.getAll('ratings'),['1','2','3']);
 assert.equal(p.get('draft_status'),'generated');
 assert.equal(p.get('answer_status'),'unanswered');
 assert.deepEqual(f.brands,[]);
 assert.equal(f.manual,false); // Do not hide low ratings lacking a manual marker.
});

test('generated reply filter is independent, persisted and treats both choices as all',()=>{
 const f={...emptyReviewFilters(),drafts:['generated'],answers:['unanswered']};
 assert.equal(reviewFilterParams(f).get('draft_status'),'generated');
 assert.equal(reviewFilterParams(f).get('answer_status'),'unanswered');
 assert.equal(reviewFilterParams({...f,drafts:['missing']}).get('draft_status'),'missing');
 assert.equal(reviewFilterParams({...f,drafts:['generated','missing']}).has('draft_status'),false);
 assert.deepEqual(readViewPreferences({getItem:()=>JSON.stringify({reviewFilters:f})},'store-a').reviewFilters,f);
 assert.deepEqual(normalizeReviewFilters({drafts:['generated','generated','bad']}).drafts,['generated']);
});
test('text and multiple ratings travel as independent server conditions',()=>{const f={...emptyReviewFilters(),ratings:['1','2','3'],text:['with_text'],brands:['A, B','EIKOSHA']};const p=reviewFilterParams(f);assert.deepEqual(p.getAll('ratings'),['1','2','3']);assert.equal(p.get('text_status'),'with_text');assert.deepEqual(p.getAll('brands'),['A, B','EIKOSHA']);assert.equal(reviewFilterParams(emptyReviewFilters()).toString(),'')});
test('both text or answer options mean either, ratings remain constrained',()=>{const p=reviewFilterParams({ratings:['2'],text:['with_text','rating_only'],answers:['answered','unanswered']});assert.equal(p.has('text_status'),false);assert.equal(p.has('answer_status'),false);assert.deepEqual(p.getAll('ratings'),['2'])});
test('saved combined filters survive restore and reject malformed values',()=>{const filters={...emptyReviewFilters(),ratings:['2'],text:['with_text'],manual:true};assert.deepEqual(readViewPreferences({getItem:()=>JSON.stringify({reviewFilters:filters})},'store-a').reviewFilters,filters);assert.deepEqual(normalizeReviewFilters({ratings:['0','2','2',null],brands:'bad',manual:'true'}),{...emptyReviewFilters(),ratings:['2']})});

test('sentiment persists separately from ratings and is removed independently',()=>{
 const f={...emptyReviewFilters(),ratings:['5'],sentiment:'negative'};
 const restored=readViewPreferences({getItem:()=>JSON.stringify({reviewFilters:f})},'shop').reviewFilters;
 assert.deepEqual(restored,f);assert.equal(reviewFilterParams(f).get('sentiment'),'negative');
 for(const sentiment of ['all','invalid',undefined]){
   const params=reviewFilterParams({...f,sentiment});assert(!params.has('sentiment'));assert.deepEqual(params.getAll('ratings'),['5']);
 }
});

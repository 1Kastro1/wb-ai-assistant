import test from 'node:test';
import assert from 'node:assert/strict';
import {recentWork,todayIncoming} from '../app/home-briefing.mjs';

test('daily snapshot uses Moscow date and distinguishes real zero from unknown data',()=>{
 const now=new Date('2026-12-20T21:05:00Z');
 assert.deepEqual(todayIncoming({updated_at:'2026-12-21T00:02:00+03:00',totals:{reviews:0,questions:0}},now),{reviews:0,questions:0});
 assert.equal(todayIncoming({updated_at:'2026-12-20T23:59:00+03:00',totals:{reviews:9,questions:3}},now),null);
 assert.equal(todayIncoming({updated_at:'2026-12-21T00:04:00+03:00',totals:{reviews:0}},now),null);
 assert.equal(todayIncoming(null,now),null);
});
test('recent work only displays verified event labels and strips all private fields',()=>{
 const start=(id,path,status=202)=>({id,path,status,method:'POST',timestamp:'2026-12-21T12:06:00+03:00',actor_name:'not for preview',details:{rule:'not for preview'}});
 const result=recentWork([
  start(1,'/jobs/question-drafts'),
  start(2,'/actions/unknown/confirm'),
  start(3,'/jobs/drafts',400),
  start(4,'/jobs/sync/questions'),
  {...start(5,'/system/action',200),timestamp:'2026-12-21T12:15:00+03:00',details:{event:'scheduled_publication_completed',raw:'not for preview'}},
 ]);
 assert.deepEqual(result.map(x=>[x.id,x.label,x.tone]),[
  ['5','Фоновая отправка завершена','result'],
  ['1','Запрошена подготовка ответов на вопросы','work'],
  ['4','Запрошена загрузка вопросов','work'],
 ]);
 assert(result.every(row=>Object.keys(row).sort().join(',')==='id,label,timestamp,tone'));
 assert.deepEqual(recentWork([]),[]);
 assert.equal(recentWork(undefined),null);
});
test('recent work is restricted to four events and rejects malformed timestamps',()=>{
 const result=recentWork(Array.from({length:7},(_,i)=>({id:i,status:202,path:'/jobs/drafts',method:'POST',timestamp:i===0?'invalid':`2026-12-21T12:0${i}:00+03:00`})));
 assert.deepEqual(result.map(x=>x.id),['6','5','4','3']);
});
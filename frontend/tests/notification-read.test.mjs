import {test} from 'node:test';
import assert from 'node:assert/strict';
import {loadNotificationSnapshot} from '../app/notification-read.mjs';
test('visiting notifications reads server flags but never resolves active incidents',async()=>{
 const calls=[],seen=[],data={active_count:1,unread:1,items:[{id:'one',read:false}]};
 await loadNotificationSnapshot(async(path,method)=>{calls.push([path,method]);if(method==='POST')return {ok:true};return calls.length===1?data:{...data,unread:0,items:[{id:'one',read:true}]}},{acknowledge:true,onSnapshot:value=>seen.push(value)});
 assert.deepEqual(calls,[['/notifications',undefined],['/notifications/read-all','POST'],['/notifications',undefined]]);
 assert.equal(seen.at(-1).unread,0);assert.equal(seen.at(-1).active_count,1);
});
test('preview and background polling are read-only; stale page does not acknowledge',async()=>{
 for(const options of [{acknowledge:false},{acknowledge:true,isCurrent:()=>false}]){
  const calls=[];await loadNotificationSnapshot(async(...args)=>{calls.push(args);return {active_count:1,unread:1}},options);
  assert.deepEqual(calls,[['/notifications']]);
 }
});
test('failed acknowledgement is not represented as a successful read',async()=>{
 const seen=[];await assert.rejects(loadNotificationSnapshot(async(path)=>{if(path.endsWith('read-all'))throw Error('offline');return {active_count:1,unread:1}},{acknowledge:true,onSnapshot:value=>seen.push(value)}),/offline/);
 assert.equal(seen.length,1);assert.equal(seen[0].unread,1);
});


test('background preview omits history but retains the actual active and unread counts',async()=>{
 const calls=[],seen=[];
 await loadNotificationSnapshot(async path=>{calls.push(path);return {active_count:3,unread:2,items:[{id:'one'}],history:[]}},{includeHistory:false,onSnapshot:v=>seen.push(v)});
 assert.deepEqual(calls,['/notifications?history=false']);
 assert.equal(seen[0].active_count,3);assert.equal(seen[0].unread,2);
});

import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createBackgroundPoller,createScrollSaver,needsFastJobPolling} from '../app/background-work.mjs';
function timers(){let fn=null,delay=null;return {setTimer(f,d){fn=f;delay=d;return 1},clearTimer(){fn=null},fire(){const next=fn;fn=null;return next?.()},delay:()=>delay}}
test('idle poll is five times less frequent and active work keeps quick updates',async()=>{const t=timers();let active=false,calls=0;const p=createBackgroundPoller({...t,load:async()=>{calls++},isActive:()=>active});p.start();assert.equal(t.delay(),15000);await t.fire();assert.equal(calls,1);active=true;await t.fire();assert.equal(t.delay(),3000);p.stop()});
test('hidden tabs pause reads and returning refreshes immediately',async()=>{const t=timers();let visible=false,calls=0;const p=createBackgroundPoller({...t,isVisible:()=>visible,load:async()=>{calls++}});p.start();await t.fire();assert.equal(calls,0);visible=true;p.wake();await Promise.resolve();await Promise.resolve();assert.equal(calls,1);p.stop()});
test('slow requests never overlap and disposed requests cannot update the page',async()=>{const t=timers();let resolve,calls=0,updates=0;const p=createBackgroundPoller({...t,load:()=>{calls++;return new Promise(r=>resolve=r)},onValue:()=>updates++});p.start();const pending=t.fire();p.wake();assert.equal(calls,1);p.stop();resolve('old scope');await pending;assert.equal(updates,0)});
test('failed polling backs off without an unhandled rejection',async()=>{const t=timers();let errors=0;const p=createBackgroundPoller({...t,load:async()=>{throw Error('offline')},onError:()=>errors++});p.start();await t.fire();assert.equal(t.delay(),30000);assert.equal(errors,1);p.stop()});
test('scroll events are coalesced and final position flushes on leaving',()=>{const t=timers();let writes=0;const s=createScrollSaver(()=>writes++,t);for(let i=0;i<100;i++)s.schedule();assert.equal(writes,0);t.fire();assert.equal(writes,1);s.schedule();s.flush();assert.equal(writes,2);s.flush();assert.equal(writes,2)});


test('a large automatic archive does not force fast polling; live explicit work does',()=>{
 const archive=Array.from({length:6000},(_,i)=>({id:String(i),kind:'draft_recheck',status:'queued',result:{account_id:'shop',target_revision:4,check_only:true}}));
 assert.equal(needsFastJobPolling(archive,'shop',100),false);
 const job={kind:'draft_recheck',status:'queued',result:{account_id:'shop',manual_check:true}};
 assert.equal(needsFastJobPolling([...archive,job],'shop',100),true);
 assert.equal(needsFastJobPolling([job],'other',100),false);
 assert.equal(needsFastJobPolling([{...job,cancel_requested:true}],'shop',100),false);
 assert.equal(needsFastJobPolling([{...job,result:{...job.result,retry_at:200}}],'shop',100),false);
 assert.equal(needsFastJobPolling([{kind:'single_question_draft',status:'running',result:{account_id:'shop'}}],'shop',100),true);
});

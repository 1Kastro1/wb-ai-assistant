import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createWorkspaceLoader,loadWorkspaceSection} from '../app/workspace-data.mjs';

test('a 17.5 second analytics calculation can complete without delaying fast cards',async()=>{
 let finish; const slow=new Promise(resolve=>{finish=resolve}); const events=[],budgets=[];
 const loader=createWorkspaceLoader(async(path,method,body,timeout)=>{
  budgets.push([path,timeout]);
  if(path.startsWith('/analytics?')){if(timeout<=17500)throw new Error('Request timed out');return slow;}
  return {ok:true};
 });
 const pending=loader.load([['stats','/analytics?days=30'],['system','/system/status']],(key,value)=>events.push([key,value]));
 await new Promise(resolve=>setImmediate(resolve));
 assert.deepEqual(events,[['system',{ok:true}]]);
 assert.equal(budgets.find(([path])=>path==='/system/status')[1],60000);
 finish({total:221679,unanswered:183388});
 const results=await pending;
 assert(results.every(result=>result.status==='fulfilled'));
 assert.deepEqual(events[1],['stats',{total:221679,unanswered:183388}]);
});

test('a failed analytics request remains retryable and is never converted to empty statistics',async()=>{
 let calls=0;const values=[];
 const loader=createWorkspaceLoader(async(path,method,body,timeout)=>{
  assert(timeout>17500&&timeout<=60000);
  if(++calls===1)throw new Error('Unavailable');return {total:12};
 });
 assert.equal((await loader.load([['stats','/analytics']],(_,value)=>values.push(value)))[0].status,'rejected');
 assert.deepEqual(values,[]);
 await loader.load([['stats','/analytics']],(_,value)=>values.push(value));
 assert.deepEqual(values,[{total:12}]);
});


test('visible feedback loads before auxiliary statistics and releases the section independently',async()=>{
 let finish,fail;
 const events=[];
 const support=new Promise((resolve,reject)=>{finish=resolve;fail=reject});
 const errors=[];
 const result=await loadWorkspaceSection({
  loadPrimary:async()=>{events.push('list');return {items:[1]}},
  loadSupport:()=>{events.push('support');return support},
  onSupportError:e=>errors.push(e.message)
 });
 assert.deepEqual(result,{items:[1]});
 assert.deepEqual(events,['list','support']);
 fail(Error('slow statistic'));
 await new Promise(resolve=>setImmediate(resolve));
 assert.deepEqual(errors,['slow statistic']);
});

test('obsolete auxiliary errors cannot replace the current section state',async()=>{
 let reject,current=true;
 const support=new Promise((_,fail)=>{reject=fail});
 const errors=[];
 await loadWorkspaceSection({loadPrimary:()=>Promise.resolve('visible'),
  loadSupport:()=>support,isCurrent:()=>current,onSupportError:e=>errors.push(e)});
 current=false;reject(Error('obsolete'));
 await new Promise(resolve=>setImmediate(resolve));
 assert.deepEqual(errors,[]);
});


test('a pending feedback list starts no competing auxiliary requests',async()=>{
 let resolve,finish;
 const events=[];
 const primary=new Promise(r=>resolve=r),support=new Promise(r=>finish=r);
 const result=loadWorkspaceSection({loadPrimary:()=>{events.push('list');return primary},
  loadSupport:()=>{events.push('support');return support}});
 await new Promise(r=>setImmediate(r));
 assert.deepEqual(events,['list']);
 resolve({items:[1]});
 assert.deepEqual(await result,{items:[1]});
 assert.deepEqual(events,['list','support']);
 finish({});
});

test('leaving a slow feedback section does not initiate any obsolete support reads',async()=>{
 let resolve,current=true,supportCalls=0;
 const result=loadWorkspaceSection({loadPrimary:()=>new Promise(r=>resolve=r),
  loadSupport:()=>{supportCalls++;return Promise.resolve({})},isCurrent:()=>current});
 current=false;resolve({items:[]});
 await result;
 await new Promise(r=>setImmediate(r));
 assert.equal(supportCalls,0);
});

test('a failed primary list still loads current auxiliary status without swallowing its error',async()=>{
 let called=0;
 await assert.rejects(loadWorkspaceSection({loadPrimary:async()=>{throw Error('offline')},
  loadSupport:()=>{called++;return Promise.resolve({})}}),/offline/);
 assert.equal(called,1);
});

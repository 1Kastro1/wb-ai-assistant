import {test} from 'node:test';
import assert from 'node:assert/strict';
import {publicationBadge} from '../app/presentation.mjs';
import {createWorkspaceLoader} from '../app/workspace-data.mjs';

test('publication mode never presents unknown or blocked permission as live',()=>{
 assert.equal(publicationBadge().tone,'unknown');
 assert.equal(publicationBadge({known:true,safeMode:true,realPublishEnabled:true}).tone,'blocked');
 assert.equal(publicationBadge({known:true,testMode:true,realPublishEnabled:true}).tone,'blocked');
 assert.equal(publicationBadge({known:true,realPublishEnabled:false}).tone,'blocked');
 assert.equal(publicationBadge({known:true,realPublishEnabled:true}).tone,'live');
});

test('workspace caches evict old filter results instead of growing indefinitely',async()=>{
 let calls=0;
 const loader=createWorkspaceLoader(async path=>({path,calls:++calls}),{maxEntries:2,now:()=>1});
 const receive=()=>{};
 for(const path of ['/one','/two','/three'])await loader.load([['data',path]],receive);
 await loader.load([['data','/three']],receive);
 assert.equal(calls,3);
 await loader.load([['data','/one']],receive);
 assert.equal(calls,4);
});

test('an in-flight load is still coalesced under cache pressure',async()=>{
 let calls=0,resolve;
 const loader=createWorkspaceLoader(async path=>{
  calls++;
  if(path==='/slow')return new Promise(done=>{resolve=done});
  return {path};
 },{maxEntries:1});
 const slow=loader.load([['data','/slow']],()=>{});
 await loader.load([['data','/fast']],()=>{});
 const same=loader.load([['data','/slow']],()=>{});
 assert.equal(calls,2);
 resolve({path:'/slow'});
 await Promise.all([slow,same]);
});


test('home activity graph follows welcome and precedes server operations in the actual page',async()=>{
 const {readFileSync}=await import('node:fs');
 const page=readFileSync(new URL('../app/page.tsx',import.meta.url),'utf8');
 const start=page.indexOf("page === 'Главная' && <section");
 const home=page.slice(start,page.indexOf('</section>',start));
 assert.ok(home.indexOf('<HomeWelcome')>=0);
 assert.ok(home.indexOf('<HomeWelcome')<home.indexOf('<HomeIncoming refreshToken'));
 assert.ok(home.indexOf('<HomeIncoming refreshToken')<home.indexOf('<OperationsCenter key='));
});

import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import {createRequire} from 'node:module';
import ts from 'typescript';
import React from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
const require=createRequire(import.meta.url);
const source=fs.readFileSync(new URL('../app/OwnerProductType.tsx',import.meta.url),'utf8');
const mod={exports:{}};
const js=ts.transpileModule(source,{compilerOptions:{module:ts.ModuleKind.CommonJS,jsx:ts.JsxEmit.ReactJSX}}).outputText;
new Function('require','exports',js)(name=>name==='./ActionButton'?{default:props=>React.createElement('button',{disabled:props.disabled},props.label)}:require(name),mod.exports);
const {default:OwnerProductType,PRODUCT_TYPES,productTypeIdentity,productTypeRequest,currentProductType}=mod.exports;
const identity={id:'ozon:test:123',marketplace:'ozon',brand:'SUN',part_number:'SYNTH-001',name:'Ремень ГРМ тест'};
const storeId='test', owner=true,canManage=true;
const product={...identity,owner_type_state:{identity,store_id:storeId,state:'unconfirmed',revision:'a'.repeat(64)}};
const req=(p=product,s=storeId,o=owner,c=canManage,t='Ремень ГРМ',confirmed=true)=>productTypeRequest(p,s,o,c,t,confirmed);
const render=(p=product,o=owner,c=canManage,busy=false)=>renderToStaticMarkup(React.createElement(OwnerProductType,{product:p,storeId,owner:o,canManage:c,busy,onSave(){throw new Error('render must not call API')},onRemove(){throw new Error('render must not call API')}}));
test('closed exact owner-confirmed payload only, no generic fact overwrite',()=>{
 assert.equal(PRODUCT_TYPES.length,16);
 assert.deepEqual(req(),{path:'/products/ozon%3Atest%3A123/facts',body:{text:'Ремень ГРМ',source:'Тип товара подтверждён владельцем',kind:'product_type',expected_identity:identity,expected_store_id:storeId,expected_previous_receipt:null,expected_owner_type_revision:'a'.repeat(64)}});
 assert.equal(req(product,storeId,false),null);
 assert.equal(req(product,storeId,true,false),null);
 assert.equal(req(product,storeId,true,true,'Другая категория'),null);
 assert.equal(req(product,storeId,true,true,'Ремень ГРМ',false),null);
 assert.equal(req(product,''),null);
 for(const field of ['id','brand','part_number','name','marketplace'])assert.equal(productTypeIdentity({...product,[field]:''}),null);
 assert.equal(productTypeIdentity({...product,marketplace:'yandex'}),null);
 assert.equal(productTypeIdentity({...product,identity_warning:'needs review'}),null);
});
test('owner-only exact product confirmation in render, no automatic save',()=>{
 const html=render();assert.match(html,/SUN · SYNTH-001/);assert.match(html,/Подтверждаю тип именно этой запчасти/);
 assert.match(html,/не подтверждает совместимость/);assert.match(html,/<button disabled="">Подтвердить тип<\/button>/);
 assert.match(html,/<option value="Ремень ГРМ">Ремень ГРМ<\/option>/);
 assert.equal(render(product,false),'');assert.equal(render(product,true,false),'');assert.equal(render({...product,part_number:''}),'');
 const page=fs.readFileSync(new URL('../app/page.tsx',import.meta.url),'utf8');
 assert.match(page,/<OwnerProductType product=\{product\} storeId=\{storeId\} owner=\{owner\} canManage=\{canManage\}/);
 assert.match(page,/\{text:fact\.trim\(\),source:source\.trim\(\)\}/);
});

test('only server current-store receipt status renders confirmed, no generic fact actions',()=>{
 const trusted={...product,owner_type_state:{identity,store_id:storeId,state:'confirmed',label:'ремень грм',receipt:'a'.repeat(32),revision:'b'.repeat(64)}};
 assert.equal(req(trusted).body.expected_previous_receipt,'a'.repeat(32));
 assert.equal(req(trusted).body.expected_owner_type_revision,'b'.repeat(64));
 assert.equal(req({...trusted,owner_type_state:{...trusted.owner_type_state,revision:''}}),null);
 assert.equal(req({...trusted,owner_type_state:{...trusted.owner_type_state,receipt:'invalid'}}),null);
 assert.deepEqual(currentProductType(trusted,storeId),{label:'ремень грм',path:'/products/ozon%3Atest%3A123/owner-type/'+'a'.repeat(32)});
 assert.match(render(trusted),/Тип подтверждён владельцем/);
 assert.match(render(trusted),/Удалить подтверждение типа/);
 assert.equal(currentProductType(trusted,'wrong'),null);
 assert.equal(render({...trusted,owner_type_state:{...trusted.owner_type_state,store_id:'wrong'}}),'');
 assert.equal(currentProductType({...trusted,part_number:'different'},storeId),null);
 assert.equal(currentProductType({...trusted,owner_type_state:{...trusted.owner_type_state,state:'needs_reconfirmation'}},storeId),null);
 assert.equal(currentProductType({...identity,facts:[{kind:'product_type',verification_status:'VERIFIED',receipt:'a'.repeat(32)}]},storeId),null);
 assert.match(render({...product,owner_type_state:{identity:null,store_id:storeId,state:'identity_conflict'}}),/сверьте бренд и единственный артикул/);
});
test('generic facts preserve index while hiding owner placeholders and raw legacy receipts',()=>{
 const src=fs.readFileSync(new URL('../app/ProductLibrary.tsx',import.meta.url),'utf8');
 const lib={exports:{}};
 const out=ts.transpileModule(src,{compilerOptions:{module:ts.ModuleKind.CommonJS,jsx:ts.JsxEmit.ReactJSX}}).outputText;
 new Function('require','exports',out)(name=>name.startsWith('./')?{default:()=>null,ProductMetrics:()=>null}:require(name),lib.exports);
 const {ProductFacts,trustedProductFact,privateOwnerTypeFact}=lib.exports;
 const raw={kind:'product_type',source:'Тип товара подтверждён владельцем',source_type:'owner_verified_product_type',text:'foreign label',verification_status:'VERIFIED',receipt:'secret'};
 assert.equal(privateOwnerTypeFact(raw),true);
 assert.equal(trustedProductFact(product,raw),false);
 const html=renderToStaticMarkup(React.createElement(ProductFacts,{product:{...product,facts:[{kind:'owner_type_private'},raw,{kind:'feature',text:'ordinary visible',source:'Карточка товара'}]},trusted:()=>false,owner:true,canManage:true,busy:false,onVerify(){},onRemove(){}}));
 assert.match(html,/ordinary visible/);
 assert.doesNotMatch(html,/foreign label|secret|owner_type_private/);
 assert.equal((html.match(/aria-label="Удалить факт"/g)||[]).length,1);
 assert.match(src,/\.map\(\(fact:Row,index:number\)=>\(\{fact,index\}\)\)\.filter/);
});

test('owner editor remounts on receipt state changes and generic UI requires snapshot CAS',()=>{
 assert.match(source,/key=\{JSON\.stringify\(\[storeId,identity,product\.owner_type_state\.revision\]\)\}/);
 const page=fs.readFileSync(new URL('../app/page.tsx',import.meta.url),'utf8');
 assert.match(page,/facts\/'\+index\+'\?expected_revision='\+encodeURIComponent\(product\.facts_revision\)/);
 assert.match(page,/facts\/'\+index\+'\/verify\?expected_revision='\+encodeURIComponent\(product\.facts_revision\)/);
 assert.match(page,/owner=\{owner&&\/\^\[0-9a-f\]\{64\}\$\/\.test\(product\.facts_revision/);
});

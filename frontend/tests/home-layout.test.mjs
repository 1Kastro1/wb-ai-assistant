import {test} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import {workspaceResources} from '../app/workspace-data.mjs';

const source=fs.readFileSync(new URL('../app/page.tsx',import.meta.url),'utf8');

test('home renders the incoming activity chart above server work in DOM order',()=>{
 const home=source.match(/<section className="home-dashboard">([\s\S]*?)<\/section>/);
 assert.ok(home,'home dashboard exists');
 const children=[...home[1].matchAll(/<(HomeWelcome|HomeIncoming|OperationsCenter)\b/g)].map(m=>m[1]);
 assert.deepEqual(children,['HomeWelcome','HomeIncoming','OperationsCenter']);
});

test('connection-only sync polling does not add background requests to home',()=>{
 const load=source.indexOf("load:()=>api('/sync/status')");
 assert.ok(load>0,'sync status poll remains available');
 const guard=source.slice(source.lastIndexOf('useEffect(() => {',load),load);
 assert.match(guard,/if \(!logged \|\| page!=='Настройки' \|\| settingsTab!=='connections'\) return;/);
 assert.equal(Object.fromEntries(workspaceResources({page:'Главная',owner:true})).sync,undefined);
 assert.equal(Object.fromEntries(workspaceResources({page:'Настройки',settingsTab:'connections',owner:true})).sync,'/sync/status');
 assert.equal(Object.fromEntries(workspaceResources({page:'Главная',owner:true})).system,undefined);
 const operations=fs.readFileSync(new URL('../app/OperationsCenter.tsx',import.meta.url),'utf8');
 assert.match(operations,/\/system\/status\?scope=all&compact=true/);
 assert.match(operations,/idleDelay:45000,errorDelay:90000/);
 assert.match(source,/refreshToken=\{homeChartRefresh\} allMarkets=/);
});

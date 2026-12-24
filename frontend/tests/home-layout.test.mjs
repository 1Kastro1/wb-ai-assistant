import {test} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import {workspaceResources} from '../app/workspace-data.mjs';

const source=fs.readFileSync(new URL('../app/page.tsx',import.meta.url),'utf8');

test('home stays focused on the overview; server work lives once in Control',()=>{
 const home=source.match(/<section className="home-dashboard">([\s\S]*?)<\/section>/);
 assert.ok(home,'home dashboard exists');
 const children=[...home[1].matchAll(/<(HomeWelcome|HomeIncoming|OperationsCenter)\b/g)].map(m=>m[1]);
 assert.deepEqual(children,['HomeWelcome','HomeIncoming']);
 const control=source.match(/<section className="home-analytics analytics-workspace"[^>]*>([\s\S]*?)<\/section>/);
 assert.ok(control,'Control analytics workspace exists');
 assert.match(control[1],/<OperationsCenter\b[\s\S]*?allMarkets=\{currentUser.role==='owner'\}/);
 assert.equal((source.match(/<OperationsCenter\b/g)||[]).length,1);
 assert.match(control[1],/onAttention=\{busy\?undefined:\(id\)=>openHomeList\(id,'reviews','attention'\)\}/);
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

test('dashboard presents its data separately from its refresh action and names the store breakdown',()=>{
 const welcome=fs.readFileSync(new URL('../app/HomeWelcome.tsx',import.meta.url),'utf8');
 const activity=fs.readFileSync(new URL('../app/HomeIncoming.tsx',import.meta.url),'utf8');
 assert.match(welcome,/<h1>Обзор маркетплейсов<\/h1>/);
 assert.match(welcome,/<ActionButton\b[^>]*onAction=\{onRefresh\}/);
 assert.match(activity,/<section className="incoming-stores" aria-labelledby="incoming-stores-heading"/);
 assert.match(activity,/<h3 id="incoming-stores-heading">По магазинам<\/h3>/);
 assert.match(activity,/onOpenStore\(store.id,'reviews',answered\)/);
 assert.match(activity,/onOpenStore\(store.id,'questions',answered\)/);
 assert.match(activity,/<svg[^>]*role="img"[\s\S]*?onKeyDown=\{moveSelection\}/);
});

test('glass home does not mount the redundant journal; chart values and Control history remain available',()=>{
 const incoming=fs.readFileSync(new URL('../app/HomeIncoming.tsx',import.meta.url),'utf8');
 const overview=fs.readFileSync(new URL('../app/GlassStoreOverview.tsx',import.meta.url),'utf8');
 const sidebar=fs.readFileSync(new URL('../app/AppSidebar.tsx',import.meta.url),'utf8');
 const glassBranch=incoming.match(/if\(props\.glassTheme\)return <GlassStoreOverview[^\n]+/);
 assert.ok(glassBranch);
 assert.doesNotMatch(glassBranch[0],/HomeWorkFeed|feed=/);
 assert.doesNotMatch(overview,/store-extras|Журнал и данные графика/);
 assert.match(overview,/<div className="sr-only"><table><caption>Подтверждённые публикации/);
 assert.match(sidebar,/\['Контроль',\[[^\]]*'История действий'/);
 assert.match(source,/page==='История действий'&&<ActivityHistory/);
});

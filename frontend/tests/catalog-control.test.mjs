import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import {createRequire} from 'node:module';
import ts from 'typescript';
import React from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
const nodeRequire=createRequire(import.meta.url);
const source=name=>fs.readFileSync(new URL('../app/'+name,import.meta.url),'utf8');

test('control separates unanswered counts, real denominators, and empty store',()=>{
 const mod={exports:{}};
 const js=ts.transpileModule(source('CatalogControl.tsx'),{compilerOptions:{module:ts.ModuleKind.CommonJS,jsx:ts.JsxEmit.ReactJSX}}).outputText;
 new Function('require','exports',js)(name=>name.endsWith('.css')||name==='./client'?{}:nodeRequire(name),mod.exports);
 const Control=mod.exports.default;
 const markup=renderToStaticMarkup(React.createElement(Control,{days:7,onOpen(){},store:{
   reviews:4,questions:6,reviews_answered:1,questions_answered:4,reviews_unanswered:3,questions_unanswered:2,
 },queue:[{id:'p',name:'Коврик',reviews:1,questions:0}]}));
 assert.match(markup,/50%/);
 assert.match(markup,/5 из 10 обращений/);
 assert.match(markup,/Коврик: вопросы без ответа" disabled/);
 const blank=renderToStaticMarkup(React.createElement(Control,{days:0,onOpen(){}}));
 assert.match(blank,/Загрузка статистики/);
 assert.doesNotMatch(blank,/0%<\/strong>/);
});

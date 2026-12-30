import {test} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import {createRequire} from 'node:module';
import ts from 'typescript';
import React from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {manualQuestionKey,readManualQuestion,writeManualQuestion,clearManualQuestionIfSame} from '../app/manual-question-buffer.mjs';
const require=createRequire(import.meta.url), noop=()=>null;
const module={exports:{}};
const compiled=ts.transpileModule(fs.readFileSync('app/QuestionCard.tsx','utf8'),{compilerOptions:{jsx:ts.JsxEmit.ReactJSX,module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText;
const scopedRequire=p=>p==='./manual-question-buffer.mjs'?{readManualQuestion,writeManualQuestion,clearManualQuestionIfSame}:p==='./vehicleIdentifiers'?{vehicleIdentifiers:()=>[]}:p==='./ReviewCard'?{GenerationProgress:noop,OwnerRuleStatus:noop}:p.startsWith('./')?{default:noop}:require(p);
new Function('require','module','exports',compiled)(scopedRequire,module,module.exports);
const Card=module.exports.default;
const question={id:'q',product:{name:'Лампа H4 5000 К',brand:'TEST'},product_id:'304346061',marketplace:'wb_question',created_at:'2026-12-30T00:00:00Z',text:'Здравствуйте какой свет будет белый или жёлтый'};
const render=(extra={})=>renderToStaticMarkup(React.createElement(Card,{detail:true,question,checked:false,toggle:noop,busy:false,assistantEnabled:true,canManage:true,generating:false,generationError:'',generate:noop,save:noop,publish:noop,storageKey:'synthetic',manualSave:noop,...extra}));
test('owner sees own-answer textarea even without a generated draft',()=>{
 const html=render();assert.match(html,/aria-label="Свой ответ"/);assert.match(html,/>Сохранить</);assert.doesNotMatch(html,/Подготовить публикацию/);
 assert.doesNotMatch(render({manualSave:undefined}),/aria-label="Свой ответ"/);
});
test('saved manual text cannot publish before full verification',()=>{
 const draft={id:'d',revision:1,model:'manual-question-1.0',text:'Белый свет',quality:{passed:false,manual_question_pending:true}};
 const waiting=render({question:{...question,draft},manualCheckPending:true});assert.match(waiting,/Ожидает проверки/);assert.match(waiting,/<button[^>]*disabled[^>]*>Подготовить публикацию<\/button>/);
 const ready=render({question:{...question,draft:{...draft,quality:{passed:true,manual_question_proof:'proof'}}}});assert.match(ready,/<button(?![^>]*disabled)[^>]*>Подготовить публикацию<\/button>/);
});
test('manual save and completion refresh are wired to the question route',()=>{
 const page=fs.readFileSync('app/page.tsx','utf8');assert.match(page,/\/manual-draft','POST',\{text,revision\}/);assert.match(page,/job\.result\?\.manual_question_check/);
});

test('unsaved buffer survives question switches and is isolated by actor/store/question',()=>{
 const m=new Map(),storage={getItem:k=>m.get(k),setItem:(k,v)=>m.set(k,v),removeItem:k=>m.delete(k)};
 const key=manualQuestionKey('actor','store','question');writeManualQuestion(storage,key,'Свой текст');
 assert.equal(readManualQuestion(storage,key),'Свой текст');
 for(const other of [manualQuestionKey('another','store','question'),manualQuestionKey('actor','other','question'),manualQuestionKey('actor','store','other')])assert.equal(readManualQuestion(storage,other),'');
 writeManualQuestion(storage,key,'');assert.equal(readManualQuestion(storage,key),'');
});
test('parallel generated draft preserves unsaved text for explicit revision choice',()=>{
 const source=fs.readFileSync('app/QuestionCard.tsx','utf8');const page=fs.readFileSync('app/page.tsx','utf8');
 assert.match(source,/q\.draft&&manualText\.trim\(\)&&manualEditor/);
 assert.match(source,/await manualSave\(submitted,revision\);if\(clearManualQuestionIfSame/);
 assert.match(source,/Сохранить мой текст вместо текущего/);assert.match(source,/Оставить текущий ответ/);
 assert.match(page,/key\.startsWith\('manual-question:'\)/);
 assert.match(page,/if\(scope!==visibleScope\.current\)return saved/);
 assert.match(page,/Ответ сохранён и уже проверен/);
});

test('late POST never clears new text entered after reopening the same question',()=>{
 const m=new Map(),storage={getItem:k=>m.get(k),setItem:(k,v)=>m.set(k,v),removeItem:k=>m.delete(k)};
 const key=manualQuestionKey('actor','store','question');writeManualQuestion(storage,key,'старый ответ');
 const submitted=readManualQuestion(storage,key);writeManualQuestion(storage,key,'новый неприменённый текст');
 assert.equal(clearManualQuestionIfSame(storage,key,submitted),false);assert.equal(readManualQuestion(storage,key),'новый неприменённый текст');
 assert.equal(clearManualQuestionIfSame(storage,key,'новый неприменённый текст'),true);assert.equal(readManualQuestion(storage,key),'');
});

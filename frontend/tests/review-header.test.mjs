import {test} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import {createRequire} from 'node:module';
import ts from 'typescript';
import React from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
const require=createRequire(import.meta.url);
const compiled=ts.transpileModule(fs.readFileSync('app/ReviewHeader.tsx','utf8'),{compilerOptions:{jsx:ts.JsxEmit.ReactJSX,module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText;
const module={exports:{}};
new Function('require','module','exports',compiled)(require,module,module.exports);
const Header=module.exports.default;
test('review heading shows automation status without a manual publication action',()=>{
 for(const [automation,publicationState,expectedStatus,expectedPolicy] of [
  [{enabled:true,state:'running'},'enabled','обрабатывают отзывы','Автовыгрузка по настройкам магазина'],
  [{enabled:true,state:'queued'},'enabled','ожидают запуска','Автовыгрузка по настройкам магазина'],
  [{enabled:false},'paused','на паузе','Автовыгрузка на паузе'],
  [{enabled:false},'disabled','на паузе','Отправка после подтверждения']
 ]){
  const html=renderToStaticMarkup(React.createElement(Header,{automation,count:30,total:100,publicationState}));
  assert(html.includes('Автоответы: '+expectedStatus));
  assert(html.includes(expectedPolicy));
  assert(html.includes('Подготовка ответов'));
  assert(!html.includes('Следующая проверка'));
  assert(html.includes('Показано 30'));
  assert.doesNotMatch(html,/<button\b|reviews-heading-actions|export-trigger|Выгрузить положительные отзывы/);
 }
});
test('reviews workspace does not mount manual bulk publication, and answer tabs retain their styles',()=>{
 const page=fs.readFileSync('app/page.tsx','utf8');
 assert.doesNotMatch(page,/BulkWbPublish|<ReviewHeader[^\n]*actions=/);
 assert.match(page,/<ReviewHeader[^\n]*automation=\{reviewAutomation\}/);
 assert.match(fs.readFileSync('app/ReviewAnswerTabs.tsx','utf8'),/import ['"]\.\/wb-publication\.css['"]/);
});

test('question schedule is distinct from review schedule; unknown and disabled are not green',()=>{
 const render=props=>renderToStaticMarkup(React.createElement(Header,{kind:'questions',count:0,total:null,...props}));
 assert.match(render({automation:{enabled:true,state:'running'},publicationState:'enabled'}),/Автоответы: обрабатывают вопросы/);
 assert.match(render({automation:{},loading:true}),/Автоответы: проверяем состояние/);
 assert.doesNotMatch(render({automation:{}}),/feedback-status on/);
 assert.match(render({automation:{enabled:true,state:'running'},assistantEnabled:false}),/Автоответы: ассистент выключен/);
 assert.match(render({automation:{enabled:false,state:'running'}}),/Автоответы: на паузе/);
});

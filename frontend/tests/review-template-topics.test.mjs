import {test} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import {createRequire} from 'node:module';
import ts from 'typescript';
import React from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
const require=createRequire(import.meta.url);
function component(file){
 const compiled=ts.transpileModule(fs.readFileSync(file,'utf8'),{compilerOptions:{jsx:ts.JsxEmit.ReactJSX,module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText;
 const module={exports:{}};
 const localRequire=name=>name.endsWith('.css')?{}:!name.startsWith('.')?require(name):component([name,name+'.tsx',name+'.ts',name+'.mjs'].map(value=>path.resolve(path.dirname(file),value)).find(value=>fs.existsSync(value)));
 new Function('require','module','exports',compiled)(localRequire,module,module.exports);return module.exports;
}
const {default:ReplyTemplates,TemplateTopics,NewTemplate}=component(path.resolve('app/ReplyTemplates.tsx'));
const render=(C,props)=>renderToStaticMarkup(React.createElement(C,props));
test('actual topic card labels each concern and distinguishes owner description',()=>{
 const html=render(TemplateTopics,{topics:['Смешанный отзыв','Нет результата очистки'],ownerTopic:'Указано владельцем'});
 for(const label of ['Тема отзыва','Смешанный отзыв','Нет результата очистки','Описание владельца','Указано владельцем'])assert(html.includes(label));
 assert.match(render(TemplateTopics,{}),/Причина не определена/);
 assert.match(render(TemplateTopics,{topics:['Положительный отзыв — без жалобы'],ownerTopic:'Хорошая доставка',positive:true}),/Что понравилось/);
});
test('actual library entry renders topic search and sorting',()=>{
 const html=render(ReplyTemplates,{});
 for(const label of ['Ответ или тема отзыва','Все темы','Сортировка','По теме отзыва (А–Я)'])assert(html.includes(label));
});

test('new template article scope is opt-in and general scope stays visible',()=>{
 const html=render(NewTemplate,{onCancel:()=>{},onSaved:()=>{}});
 assert.match(html,/Только для конкретного артикула \(необязательно\)/);
 assert.match(html,/Шаблон доступен на Wildberries, Ozon и Яндекс Маркете/);
 assert(!html.includes('Проверить товар'));
});

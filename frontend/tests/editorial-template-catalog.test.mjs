import {test} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
const read=(path)=>fs.readFileSync(new URL(path,import.meta.url),'utf8');

test('editorial catalogue is a collapsed, read-only view using existing theme classes',()=>{
 const source=read('../app/ReplyTemplates.tsx');
 const theme=read('../app/glass-theme.css');
 const library=read('../app/reply-library.css');
 const match=source.match(/\{editorial&&<details className="card">([\s\S]*?)<\/details>\}/);
 assert.ok(match,'catalogue uses native closed disclosure (no open prop)');
 const block=match[1];
 assert.match(block,/<summary>Согласованные шаблоны для похожих отзывов/);
 assert.match(block,/editorial\.enabled/);
 assert.match(block,/Отправка и обучение отключены/);
 assert.match(block,/условные сценарии/);
 assert.match(block,/item\.scope/);
 assert.match(block,/item\.body/);
 assert.match(block,/className="template-list"/);
 assert.match(block,/className="template-card"/);
 assert.match(block,/className="library-answer template-text"/);
 assert.doesNotMatch(block,/<(?:button|textarea|input|form)\b|onClick|onSubmit|clipboard|contentEditable/);
 assert.equal((source.match(/api\('\/review-library\/editorial-templates'\)/g)||[]).length,1);
 assert.match(theme,/\.template-card[\s\S]{0,800}var\(--theme-/);
 assert.match(theme,/\.template-text/);
 assert.match(library,/\.template-card\s*\{/);
 assert.match(library,/\.template-text\s*\{/);
});

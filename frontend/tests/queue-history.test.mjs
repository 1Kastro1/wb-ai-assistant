import {test} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';

test('full job history is an on-demand feature, separate from the compact poller',()=>{
 const panel=fs.readFileSync(new URL('../app/OperationsCenter.tsx',import.meta.url),'utf8');
 const history=fs.readFileSync(new URL('../app/QueueHistory.tsx',import.meta.url),'utf8');
 assert.match(panel,/showHistory&&<QueueHistory/);
 assert.match(panel,/dynamic\(\(\)=>import\('\.\/QueueHistory'\)/);
 assert.match(history,/const LIMIT=25/);
 assert.match(history,/\/system\/queue-page\?/);
 assert.match(history,/return\(\)=>\{current=false\}/);
 assert.doesNotMatch(history,/setInterval|createBackgroundPoller|['"]POST['"]/);
});

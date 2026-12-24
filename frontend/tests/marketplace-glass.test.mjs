import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const css=readFileSync(new URL('../app/glass-selection.css',import.meta.url),'utf8');

test('idle marketplace rows are transparent and no longer carry legacy card contours',()=>{
 const idle=css.match(/\.market-switcher > button:not\(\[aria-current=page\]\)\s*\{([^}]+)\}/)?.[1];
 assert.ok(idle);
 for(const property of [/background:transparent/,/border-color:transparent/,/box-shadow:none/])assert.match(idle,property);
 for(const state of ['hover','active']){
  const feedback=css.match(new RegExp('\\.market-switcher > button:not\\(\\[aria-current=page\\]\\):'+state+':not\\(:disabled\\)\\s*\\{([^}]+)\\}'))?.[1];
  assert.ok(feedback);
  assert.match(feedback,/radial-gradient\(ellipse at center/);
  assert.match(feedback,/transparent 76%/);
  assert.match(feedback,/border-color:transparent/);
  assert.match(feedback,/box-shadow:none/);
 }
});
test('market switcher keeps the selected perimeter and visible keyboard focus',()=>{
 const active=css.match(/\.market-switcher > button\.active\[aria-current=page\]\s*\{([^}]+)\}/)?.[1];
 assert.ok(active);
 assert.match(active,/var\(--selection-edge\)/);
 assert.match(active,/var\(--selection-halo\)/);
 assert.match(css,/\.market-switcher > button:focus-visible\s*\{\s*outline:2px solid var\(--theme-focus\)/);
 assert.match(css,/\.sidebar\[data-input-mode=pointer\] \.market-switcher > button:focus\s*\{\s*outline:none/);
 assert.match(css,/\[data-glass-motion=off\] \.sidebar \.market-switcher > button,/);
 assert.match(css,/\(prefers-reduced-motion:reduce\)\s*\{\s*[^{}]+\.market-switcher > button \{transition:none\}/);
});

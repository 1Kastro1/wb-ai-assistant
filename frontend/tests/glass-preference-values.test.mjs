import test from 'node:test';
import assert from 'node:assert/strict';
import {defaults,normalizeGlass} from '../app/glass-preference-values.ts';
test('old account preferences survive the schema extension without changing pauses or brightness',()=>{
 assert.deepEqual(normalizeGlass({transparency:40,speed:150,blur:10,lights:false,motion:false}),{...defaults,transparency:40,speed:150,blur:10,lights:false,motion:false});
});
test('new ranges include both endpoints; off, dark and paused are independent valid values',()=>{
 assert.deepEqual(normalizeGlass({transparency:0,blur:77,speed:999,lightCount:-4,brightness:-1,motion:true,sculptureMotion:false}),{...defaults,transparency:10,blur:24,speed:200,lightCount:0,brightness:0,sculptureMotion:false});
 assert.deepEqual(normalizeGlass({transparency:110,blur:-1,speed:-1,lightCount:81,brightness:120}),{...defaults,transparency:90,blur:0,speed:25,lightCount:80,brightness:100});
 assert.deepEqual(normalizeGlass({brightness:'80',lights:null,lightCount:NaN}),defaults);
});

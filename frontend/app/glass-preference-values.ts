export type GlassPreferences={transparency:number;blur:number;speed:number;lightCount:number;brightness:number;lights:boolean;motion:boolean;sculptureMotion:boolean};
export const defaults:GlassPreferences={transparency:60,blur:5,speed:100,lightCount:48,brightness:100,lights:true,motion:true,sculptureMotion:true};
export function normalizeGlass(value:unknown):GlassPreferences{
 const raw=value&&typeof value==='object'?value as Partial<GlassPreferences>:{};
 const number=(field:unknown,fallback:number,min:number,max:number)=>typeof field==='number'&&Number.isFinite(field)?Math.min(max,Math.max(min,Math.round(field))):fallback;
 const flag=(field:unknown,fallback:boolean)=>typeof field==='boolean'?field:fallback;
 return {transparency:number(raw.transparency,defaults.transparency,10,90),blur:number(raw.blur,defaults.blur,0,24),speed:number(raw.speed,defaults.speed,25,200),lightCount:number(raw.lightCount,defaults.lightCount,0,80),brightness:number(raw.brightness,defaults.brightness,0,100),lights:flag(raw.lights,true),motion:flag(raw.motion,true),sculptureMotion:flag(raw.sculptureMotion,true)};
}

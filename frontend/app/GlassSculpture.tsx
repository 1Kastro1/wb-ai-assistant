'use client';

import {useEffect,useRef,useState} from 'react';
import './glass-sculpture.css';

export type GlassSculptureTheme='pearl'|'ice'|'glass-graphite';

const variants:Record<GlassSculptureTheme,number>={pearl:0,ice:1,'glass-graphite':2};
const vertexShader='attribute vec2 p; void main(){gl_Position=vec4(p,0.,1.);}';
// Optical-glass raymarch from the supplied interactive reference. There are no textures,
// remote resources or data sources. The only uniforms are size, time and theme.
const fragmentShader=`
precision highp float;
  uniform vec2 res; uniform float time; uniform float theme;
  mat2 rot(float a){float c=cos(a),s=sin(a);return mat2(c,-s,s,c);}
  float scene(vec3 p){
    p.xy*=rot(.47+.20*sin(time*.30)); p.yz*=rot(.76+.20*sin(time*.38)); p.xz*=rot(.34+time*.24);
    float a=atan(p.z,p.x);
    float radial=length(p.xz);
    float center=.67+.087*cos(3.*a);
    float height=.17*sin(3.*a);
    return length(vec2(radial-center,p.y-height))-.28;
  }
  vec3 norm(vec3 p){vec2 e=vec2(.001,0.);return normalize(vec3(scene(p+e.xyy)-scene(p-e.xyy),scene(p+e.yxy)-scene(p-e.yxy),scene(p+e.yyx)-scene(p-e.yyx)));}
  vec3 env(vec3 d){
    vec3 base=theme<.5?vec3(.91,.90,.88):theme<1.5?vec3(.78,.87,1.):vec3(.57,.48,.39);
    vec3 c=base*(.48+.65*smoothstep(-.6,.68,d.y));
    float h=d.y+.15*d.x;
    c*=.14+.86*smoothstep(.04,.16,abs(h-.16));
    c+=vec3(1.15)*(1.-smoothstep(.035,.12,abs(h-.65)));
    c+=vec3(1.05)*(1.-smoothstep(.025,.105,abs(d.x+.51)))*smoothstep(-.6,.17,d.y);
    c+=vec3(1.35)*(1.-smoothstep(.025,.12,abs(d.x-.81)))*smoothstep(-.3,.3,d.z);
    c+=vec3(1.15)*smoothstep(.73,.88,-d.y);
    c*=.15+.85*smoothstep(-.92,-.59,d.x);
    return c;
  }
  void main(){
    vec2 uv=(gl_FragCoord.xy-.5*res)/res.y;
    vec3 ro=vec3(0.,.05,3.8), rd=normalize(vec3(uv*1.62,-2.5));
    float t=0.; float hit=0.;
    for(int i=0;i<96;i++){float h=scene(ro+rd*t);if(h<.001){hit=1.;break;}t+=h*.8;if(t>7.)break;}
    if(hit<.5){
      float shadow=exp(-pow(abs(uv.x)/.25,2.)-pow(abs(uv.y+.393)/.042,2.))*.26;
      // Premultiply every pixel, including fully transparent misses. A
      // nonzero RGB at alpha zero can leak a rectangular canvas on some GPUs.
      shadow=shadow<.002?0.:shadow;
      gl_FragColor=vec4(vec3(.15,.16,.18)*shadow,shadow);return;
    }
    vec3 p=ro+rd*t, n=norm(p); float facing=max(dot(-rd,n),0.);
    float fres=pow(1.-facing,3.);
    vec3 refl=reflect(rd,n); vec3 refr=refract(rd,n,1./1.48);
    vec3 tint=theme<.5?vec3(.87,.89,.90):theme<1.5?vec3(.78,.89,1.):vec3(1.,.84,.56);
    vec3 reflection=env(refl);
    vec3 inside=p+refr*.012;
    for(int k=0;k<22;k++){float dist=-scene(inside); if(dist<.0005)break;inside+=refr*dist*.82;}
    vec3 inner=-norm(inside);
    vec3 outDir=refract(refr,inner,1.48);
    vec3 bounced=reflect(refr,inner);
    vec3 transmission=(length(outDir)<.1?env(bounced)*.72:env(outDir)*.78+.22*env(bounced))*tint;
    float lines=pow(max(dot(reflect(-normalize(vec3(-.6,.8,1.)),n),-rd),0.),30.);
    float edge=pow(1.-facing,1.6);
    vec3 color=mix(transmission,reflection,.32+.44*fres)+vec3(lines*.48);
    color+=tint*edge*.10;
    float alpha=clamp(.76+edge*.27+lines*.3,0.,.99);
    // Soft highlight roll-off avoids clipped white contour streaks.
    color=color/(vec3(1.)+color*.36);
    gl_FragColor=vec4(clamp(color,0.,1.)*alpha,alpha);
  }
`;

function compile(gl:WebGLRenderingContext,type:number,source:string){
 const shader=gl.createShader(type);
 if(!shader)return null;
 gl.shaderSource(shader,source);
 gl.compileShader(shader);
 if(gl.getShaderParameter(shader,gl.COMPILE_STATUS))return shader;
 gl.deleteShader(shader);
 return null;
}

function prepare(gl:WebGLRenderingContext){
 const vertex=compile(gl,gl.VERTEX_SHADER,vertexShader);
 const fragment=compile(gl,gl.FRAGMENT_SHADER,fragmentShader);
 const program=gl.createProgram();
 const buffer=gl.createBuffer();
 const release=()=>{
  if(buffer)gl.deleteBuffer(buffer);
  if(program)gl.deleteProgram(program);
  if(vertex)gl.deleteShader(vertex);
  if(fragment)gl.deleteShader(fragment);
 };
 if(!vertex||!fragment||!program||!buffer){release();return null}
 gl.attachShader(program,vertex);
 gl.attachShader(program,fragment);
 gl.linkProgram(program);
 if(!gl.getProgramParameter(program,gl.LINK_STATUS)){release();return null}
 const position=gl.getAttribLocation(program,'p');
 const resolution=gl.getUniformLocation(program,'res');
 const time=gl.getUniformLocation(program,'time');
 const theme=gl.getUniformLocation(program,'theme');
 if(position<0||!resolution||!time||!theme){release();return null}
 gl.useProgram(program);
 gl.bindBuffer(gl.ARRAY_BUFFER,buffer);
 gl.bufferData(gl.ARRAY_BUFFER,new Float32Array([-1,-1,1,-1,-1,1,-1,1,1,-1,1,1]),gl.STATIC_DRAW);
 gl.enableVertexAttribArray(position);
 gl.vertexAttribPointer(position,2,gl.FLOAT,false,0,0);
 return {release,uniforms:{resolution,time,theme}};
}

export default function GlassSculpture({theme}:{theme:GlassSculptureTheme}){
 const canvasRef=useRef<HTMLCanvasElement>(null);
 const variantRef=useRef(variants[theme]);
 const redrawRef=useRef<(() => void)|null>(null);
 const [renderer,setRenderer]=useState<'fallback'|'webgl'>('fallback');

 useEffect(()=>{
  variantRef.current=variants[theme];
  redrawRef.current?.();
 },[theme]);

 useEffect(()=>{
  const surface=canvasRef.current;
  if(!surface)return;
  const canvas=surface;
  let gl:WebGLRenderingContext|null=null;
  try{
   gl=canvas.getContext('webgl',{alpha:true,antialias:false,premultipliedAlpha:true,powerPreference:'low-power'});
  }catch{return}
  if(!gl)return;

  const context=gl;
  const resource=prepare(context);
  if(!resource)return;
  const {uniforms,release}=resource;

  const reduced=window.matchMedia('(prefers-reduced-motion: reduce)');
  const shell=canvas.closest<HTMLElement>('[data-glass-theme]');
  let onscreen=typeof IntersectionObserver==='undefined';
  let dirty=true,disposed=false,lost=false,ready=false,paused=true;
  const maxSize=384;
  let frame=0,elapsed=0,lastDraw:number|null=null,nextDraw=0;
  const frameInterval=1000/30;
  const motion=()=>!reduced.matches&&shell?.dataset.glassMotion!=='off'&&shell?.dataset.glassSculptureMotion!=='off';
  const visible=()=>!disposed&&!lost&&onscreen&&!document.hidden;

  function stop(){
   if(frame)cancelAnimationFrame(frame);
   frame=0;
   lastDraw=null;
   nextDraw=0;
  }
  function schedule(){
   if(visible()&&!frame)frame=requestAnimationFrame(draw);
  }
  function invalidate(){
   dirty=true;
   schedule();
  }
  function draw(now:number){
   frame=0;
   if(!visible())return;
   const animating=motion();
   if(animating&&!dirty&&nextDraw&&now+1<nextDraw){schedule();return}
   if(!dirty&&!animating)return;
   if(dirty){
    // CSS size stays stable on resize. Limit raster cost on high-DPI screens.
    const dpr=Math.min((window.devicePixelRatio||1)*1.4,1.5);
    const size=Math.max(2,Math.min(maxSize,Math.round(canvas.clientWidth*dpr)));
    if(canvas.width!==size||canvas.height!==size){
     canvas.width=canvas.height=size;
     context.viewport(0,0,size,size);
     context.uniform2f(uniforms.resolution,size,size);
    }
   }
   if(animating&&!paused&&lastDraw!==null)elapsed+=Math.min(.1,(now-lastDraw)/1000);
   lastDraw=animating?now:null;
   if(animating){
    nextDraw=nextDraw ? nextDraw+frameInterval : now+frameInterval;
    if(nextDraw<now-frameInterval)nextDraw=now+frameInterval;
   }else nextDraw=0;
   paused=!animating;
   dirty=false;
   context.uniform1f(uniforms.time,elapsed);
   context.uniform1f(uniforms.theme,variantRef.current);
   context.drawArrays(context.TRIANGLES,0,6);
   if(!ready){ready=true;setRenderer('webgl')}
   if(animating)schedule();
  }
  function motionChanged(){
   // Cancel an outstanding animation immediately; a static frame stays on canvas.
   stop();
   if(motion()||dirty)schedule();
  }
  function visibilityChanged(){
   if(!visible()){stop();return}
   invalidate();
  }
  function contextLost(){
   lost=true;
   stop();
   setRenderer('fallback');
  }

  redrawRef.current=invalidate;
  const intersection=typeof IntersectionObserver==='undefined'?null:new IntersectionObserver(entries=>{
   onscreen=entries.some(entry=>entry.isIntersecting);
   visibilityChanged();
  });
  const resize=typeof ResizeObserver==='undefined'?null:new ResizeObserver(invalidate);
  const preference=shell&&typeof MutationObserver!=='undefined'?new MutationObserver(motionChanged):null;
  intersection?.observe(canvas);
  resize?.observe(canvas);
  if(preference&&shell)preference.observe(shell,{attributes:true,attributeFilter:['data-glass-motion','data-glass-sculpture-motion']});
  canvas.addEventListener('webglcontextlost',contextLost);
  document.addEventListener('visibilitychange',visibilityChanged);
  window.addEventListener('resize',invalidate);
  reduced.addEventListener('change',motionChanged);
  invalidate();

  return()=>{
   disposed=true;
   stop();
   redrawRef.current=null;
   intersection?.disconnect();
   resize?.disconnect();
   preference?.disconnect();
   canvas.removeEventListener('webglcontextlost',contextLost);
   document.removeEventListener('visibilitychange',visibilityChanged);
   window.removeEventListener('resize',invalidate);
   reduced.removeEventListener('change',motionChanged);
   release();
  };
 },[]);

 return <div className="glass-sculpture" data-renderer={renderer} data-material={theme} aria-hidden="true">
  <span className="glass-sculpture-fallback"/>
  <canvas ref={canvasRef} width={2} height={2}/>
 </div>;
}

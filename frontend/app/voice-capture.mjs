// Manual capture only: one explicit press starts; silence after speech ends it.
// Timing comes from captured samples, not timers that browsers throttle.
export const MANUAL_VOICE={threshold:.006,speechMs:100,silenceMs:1000,waitMs:12000,maxMs:25000};
export function createManualVoiceDetector(sampleRate,options=MANUAL_VOICE){
 let elapsed=0,voiced=0,silence=0,heard=false,peak=0;
 return {
  push(chunk){
   let power=0;for(let i=0;i<chunk.length;i+=8)power+=chunk[i]*chunk[i];
   const level=Math.sqrt(power/Math.max(1,Math.ceil(chunk.length/8)));
   const ms=chunk.length/sampleRate*1000;
   peak=Math.max(peak,level);elapsed+=ms;
   if(level>=options.threshold){voiced+=ms;silence=0;if(voiced>=options.speechMs)heard=true}
   else{silence+=ms;if(!heard&&silence>=200)voiced=0}
   const finish=heard&&(silence>=options.silenceMs||elapsed>=options.maxMs)?'send':!heard&&elapsed>=options.waitMs?'empty':null;
   return {level:Math.min(1,level/.035),heard,finish};
  },
  hasAudio(){return elapsed>=250&&peak>=.001},
 };
}

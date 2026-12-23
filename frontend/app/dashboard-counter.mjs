// Display-only easing. Values and publication statistics remain untouched.
export const dashboardCountDuration=720;
export function dashboardCountStart(previous,next,sameScope){
 if(next===null||next===0)return next;
 if(!sameScope||previous===null)return Math.min(1,next);
 return previous;
}
export function dashboardCountAt(from,to,elapsed){
 if(elapsed>=dashboardCountDuration)return to;
 const p=Math.max(0,Math.min(1,elapsed/dashboardCountDuration));
 return from+(to-from)*(1-(1-p)**3);
}

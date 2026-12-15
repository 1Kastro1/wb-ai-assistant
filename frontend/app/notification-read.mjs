/** Keep read acknowledgement separate from resolving an incident.
 * The existing read-all API uses shared read flags for common incidents.
 * @param {any} api
 * @param {{acknowledge?:boolean,includeHistory?:boolean,isCurrent?:()=>boolean,onSnapshot?:(value:any)=>void}} options
 */
export async function loadNotificationSnapshot(api,{acknowledge=false,includeHistory=true,isCurrent=()=>true,onSnapshot=()=>{}}={}){
 const path=includeHistory?'/notifications':'/notifications?history=false';
 const data=await api(path);
 if(!isCurrent())return;
 onSnapshot(data);
 if(acknowledge&&typeof data.active_count==='number'&&data.unread>0){
  await api('/notifications/read-all','POST');
  if(!isCurrent())return;
  const fresh=await api(path);
  if(isCurrent())onSnapshot(fresh);
 }
}

"use client";
import {useEffect,useRef,useState} from 'react';
type Draft={job:string;text:string;baseline:string;context:string};
const STAGE_LABELS:Record<string,string>={
 thinking:'กำลังคิดและวิเคราะห์…',
 reading_receipt:'กำลังอ่านสลิป…',
 lookup:'กำลังค้นข้อมูลบัญชี…',
 checking_draft:'กำลังตรวจความถูกต้องของร่าง…',
 repairing:'กำลังตรวจคำถามและเงื่อนไขอีกครั้ง',
 summarizing:'กำลังสรุปคำตอบ…',
};
export function useChatStream(wid:string,cid:string,enabled:boolean,lastAssistant:string,onDone:()=>Promise<void>){
 const [draft,setDraft]=useState<Draft|null>(null),[notice,setNotice]=useState(''),[connected,setConnected]=useState(false);
 const [reconnectTick,setReconnectTick]=useState(0);
 const done=useRef(onDone),latest=useRef(lastAssistant),retired=useRef(new Set<string>());done.current=onDone;latest.current=lastAssistant;
 const context=wid+':'+cid;
 function retire(job:string){retired.current.add(job);if(retired.current.size>100)retired.current.delete(retired.current.values().next().value!);}
 useEffect(()=>{if(draft&&draft.context===context&&lastAssistant!==draft.baseline){retire(draft.job);setDraft(null);}},[lastAssistant,draft,context]);
 useEffect(()=>{
  setDraft(null);setNotice('');setConnected(false);retired.current.clear();if(!enabled||!wid||!cid)return;
  let active=true,silentClose=false;
  const source=new EventSource(`/api/workspaces/${encodeURIComponent(wid)}/conversations/${encodeURIComponent(cid)}/events`);
  source.onmessage=event=>{if(!active)return;try{
   const value=JSON.parse(event.data);
   if((value.kind==='start'||value.kind==='delta'||value.kind==='progress'||value.kind==='reset_draft')&&retired.current.has(value.job_id))return;
   if(value.kind==='ready'){setConnected(true);setNotice('');}
   else if(value.kind==='reconnect'){silentClose=true;source.close();if(active)setReconnectTick(t=>t+1);}
   else if(value.kind==='start'){setNotice('');setDraft(old=>({job:value.job_id,text:'',baseline:old&&old.job===value.job_id?old.baseline:latest.current,context}));}
   else if(value.kind==='reset_draft'){setDraft(old=>old&&old.job===value.job_id?{...old,text:''}:old);}
   else if(value.kind==='progress'){if(STAGE_LABELS[value.stage])setNotice(STAGE_LABELS[value.stage]);}
   else if(value.kind==='delta'&&typeof value.text==='string'){
    setNotice('');
    setDraft(old=>value.snapshot===true
     ?{job:value.job_id,text:value.text.slice(0,16000),baseline:old&&old.job===value.job_id?old.baseline:latest.current,context}
     :old&&old.job===value.job_id?{...old,text:(old.text+value.text).slice(0,16000)}
     :{job:value.job_id,text:value.text.slice(0,16000),baseline:latest.current,context});
   }
   else if(value.kind==='done'){setNotice('');retire(value.job_id);void done.current().catch(()=>{if(active)setNotice('กำลังตรวจคำตอบล่าสุด…');}).finally(()=>{if(active)setDraft(old=>old?.job===value.job_id?null:old);});}
   else if(value.kind==='stopping'||value.kind==='cancelled'){retire(value.job_id);setDraft(old=>old?.job===value.job_id?null:old);setNotice(value.kind==='stopping'?'ส่งคำขอหยุดแล้ว กำลังปิดการเชื่อมต่อ AI…':'หยุดคำตอบแล้ว');if(value.kind==='cancelled')void done.current().catch(()=>{});}
   else if(value.kind==='failed'){retire(value.job_id);setDraft(old=>old?.job===value.job_id?null:old);setNotice(typeof value.message==='string'?value.message:'เตรียมคำตอบไม่สำเร็จ กรุณาลองส่งข้อความอีกครั้ง');}
   else if(value.kind==='closed'){silentClose=true;setConnected(false);setDraft(null);setNotice('ห้องหมดอายุหรือสิทธิ์เปลี่ยน กรุณาเปิดบทสนทนาใหม่');source.close();}
   else if(value.kind==='unavailable'){setConnected(false);setDraft(null);setNotice('แสดงคำตอบเมื่อพร้อม ระบบยังตรวจคำตอบให้อยู่');}
  }catch{}};
  source.onerror=()=>{if(active&&!silentClose){setConnected(false);setDraft(null);setNotice('การเชื่อมต่อสะดุด กำลังเชื่อมต่อใหม่…');}};
  return()=>{active=false;silentClose=true;source.close();};
 },[wid,cid,enabled,reconnectTick]);
 function stopPreview(job:string){retire(job);setDraft(old=>old?.job===job?null:old);setNotice('ส่งคำขอหยุดแล้ว กำลังปิดการเชื่อมต่อ AI…');}
 return {stopPreview,draft:draft?.context===context&&draft.baseline===lastAssistant?draft:null,streamNotice:notice,streamConnected:connected};
}

"use client";
import {useEffect,useRef,useState} from 'react';
type Draft={job:string;text:string;thought:string;baseline:string;context:string};
type PendingChunk={job:string;text:string;snapshot:boolean};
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
 const [completedThoughts,setCompletedThoughts]=useState<Record<string,string>>({});
 const [reconnectTick,setReconnectTick]=useState(0);
 const done=useRef(onDone),latest=useRef(lastAssistant),retired=useRef(new Set<string>());
 const lastThought=useRef<{job:string;thought:string;baseline:string;context:string}|null>(null);
 done.current=onDone;latest.current=lastAssistant;
 const context=wid+':'+cid;
 function retire(job:string){retired.current.add(job);if(retired.current.size>100)retired.current.delete(retired.current.values().next().value!);}
 useEffect(()=>{
  setCompletedThoughts({});
  lastThought.current=null;
 },[wid,cid]);
 useEffect(()=>{
  if(lastThought.current&&lastThought.current.context===context&&lastAssistant&&lastAssistant!==lastThought.current.baseline&&lastThought.current.thought.trim()){
   const saved=lastThought.current.thought.trim();
   lastThought.current=null;
   setCompletedThoughts(old=>({...old,[lastAssistant]:saved}));
  }
  if(draft&&draft.context===context&&lastAssistant!==draft.baseline){
   if(draft.thought.trim()&&lastAssistant){
    const saved=draft.thought.trim();
    setCompletedThoughts(old=>old[lastAssistant]?old:{...old,[lastAssistant]:saved});
   }
   retire(draft.job);
   setDraft(null);
  }
 },[lastAssistant,draft,context]);
 useEffect(()=>{
  setDraft(null);setNotice('');setConnected(false);retired.current.clear();if(!enabled||!wid||!cid)return;
  let active=true,silentClose=false,rafId=0;
  let pendingDelta:PendingChunk|null=null;
  let pendingThought:PendingChunk|null=null;

  function flush(){
   if(rafId){cancelAnimationFrame(rafId);rafId=0;}
   const delta=pendingDelta;
   const thought=pendingThought;
   pendingDelta=null;
   pendingThought=null;
   if(!active||(!delta&&!thought))return;
   setDraft(old=>{
    const job=(delta||thought)!.job;
    const sameJob=Boolean(old&&old.job===job);
    const baseline=sameJob?old!.baseline:latest.current;
    let nextText=sameJob?old!.text:'';
    let nextThought=sameJob?old!.thought:'';
    if(delta){
     nextText=delta.snapshot?delta.text.slice(0,16000):(nextText+delta.text).slice(0,16000);
    }
    if(thought){
     nextThought=thought.snapshot?thought.text.slice(0,12000):(nextThought+thought.text).slice(0,12000);
    }
    if(nextThought.trim()){
     lastThought.current={job,thought:nextThought,baseline,context};
    }
    return {job,text:nextText,thought:nextThought,baseline,context};
   });
  }

  function scheduleFlush(){
   if(rafId)return;
   rafId=requestAnimationFrame(()=>flush());
  }

  function clearBuffers(){
   if(rafId){cancelAnimationFrame(rafId);rafId=0;}
   pendingDelta=null;
   pendingThought=null;
  }

  const source=new EventSource(`/api/workspaces/${encodeURIComponent(wid)}/conversations/${encodeURIComponent(cid)}/events`);
  source.onmessage=event=>{if(!active)return;try{
   const value=JSON.parse(event.data);
   if((value.kind==='start'||value.kind==='delta'||value.kind==='thought'||value.kind==='progress'||value.kind==='reset_draft')&&retired.current.has(value.job_id))return;
   if(value.kind==='ready'){setConnected(true);setNotice('');}
   else if(value.kind==='reconnect'){flush();silentClose=true;source.close();if(active)setReconnectTick(t=>t+1);}
   else if(value.kind==='start'){clearBuffers();setNotice('');setDraft(old=>({job:value.job_id,text:'',thought:'',baseline:old&&old.job===value.job_id?old.baseline:latest.current,context}));}
   else if(value.kind==='reset_draft'){clearBuffers();setDraft(old=>old&&old.job===value.job_id?{...old,text:''}:old);}
   else if(value.kind==='progress'){if(STAGE_LABELS[value.stage])setNotice(STAGE_LABELS[value.stage]);}
   else if(value.kind==='thought'&&typeof value.text==='string'){
    if(!value.text)return;
    pendingThought=value.snapshot===true
     ?{job:value.job_id,text:value.text.slice(0,12000),snapshot:true}
     :pendingThought&&pendingThought.job===value.job_id
      ?{...pendingThought,text:(pendingThought.text+value.text).slice(0,12000)}
      :{job:value.job_id,text:value.text.slice(0,12000),snapshot:false};
    scheduleFlush();
   }
   else if(value.kind==='delta'&&typeof value.text==='string'){
    setNotice('');
    pendingDelta=value.snapshot===true
     ?{job:value.job_id,text:value.text.slice(0,16000),snapshot:true}
     :pendingDelta&&pendingDelta.job===value.job_id
      ?{...pendingDelta,text:(pendingDelta.text+value.text).slice(0,16000)}
      :{job:value.job_id,text:value.text.slice(0,16000),snapshot:false};
    scheduleFlush();
   }
   else if(value.kind==='done'){flush();setNotice('');retire(value.job_id);void done.current().catch(()=>{if(active)setNotice('กำลังตรวจคำตอบล่าสุด…');}).finally(()=>{if(active)setDraft(old=>old?.job===value.job_id?null:old);});}
   else if(value.kind==='stopping'||value.kind==='cancelled'){clearBuffers();retire(value.job_id);setDraft(old=>old?.job===value.job_id?null:old);setNotice(value.kind==='stopping'?'ส่งคำขอหยุดแล้ว กำลังปิดการเชื่อมต่อ AI…':'หยุดคำตอบแล้ว');if(value.kind==='cancelled')void done.current().catch(()=>{});}
   else if(value.kind==='failed'){clearBuffers();retire(value.job_id);setDraft(old=>old?.job===value.job_id?null:old);setNotice(typeof value.message==='string'?value.message:'เตรียมคำตอบไม่สำเร็จ กรุณาลองส่งข้อความอีกครั้ง');}
   else if(value.kind==='closed'){clearBuffers();silentClose=true;setConnected(false);setDraft(null);setNotice('ห้องหมดอายุหรือสิทธิ์เปลี่ยน กรุณาเปิดบทสนทนาใหม่');source.close();}
   else if(value.kind==='unavailable'){clearBuffers();setConnected(false);setDraft(null);setNotice('แสดงคำตอบเมื่อพร้อม ระบบยังตรวจคำตอบให้อยู่');}
  }catch{}};
  source.onerror=()=>{if(active&&!silentClose){clearBuffers();setConnected(false);setDraft(null);setNotice('การเชื่อมต่อสะดุด กำลังเชื่อมต่อใหม่…');}};
  return()=>{active=false;silentClose=true;clearBuffers();source.close();};
 },[wid,cid,enabled,reconnectTick]);
 function stopPreview(job:string){retire(job);setDraft(old=>old?.job===job?null:old);setNotice('ส่งคำขอหยุดแล้ว กำลังปิดการเชื่อมต่อ AI…');}
 return {stopPreview,draft:draft?.context===context&&draft.baseline===lastAssistant?draft:null,completedThoughts,streamNotice:notice,streamConnected:connected};
}

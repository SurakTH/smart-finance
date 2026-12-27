"use client";
import {useEffect,useRef,useState} from 'react';

export type LiveDraft={job:string;text:string;thought:string;baseline:string;context:string};
type PendingChunk={job:string;text:string;snapshot:boolean};

const STAGE_LABELS:Record<string,string>={
 thinking:'กำลังคิดและวิเคราะห์…',
 reading_receipt:'กำลังอ่านสลิป…',
 lookup:'กำลังค้นข้อมูลบัญชี…',
 checking_draft:'กำลังตรวจความถูกต้องของร่าง…',
 repairing:'กำลังตรวจคำถามและเงื่อนไขอีกครั้ง…',
 summarizing:'กำลังสรุปคำตอบ…',
};

const MAX_SSE_RETRIES = 5;

export function useChatStream(wid:string,cid:string,enabled:boolean,lastAssistant:string,onDone:()=>Promise<void>){
 const [draft,setDraft]=useState<LiveDraft|null>(null),[notice,setNotice]=useState(''),[connected,setConnected]=useState(false);
 const [completedThoughts,setCompletedThoughts]=useState<Record<string,string>>({});
 const [reconnectTick,setReconnectTick]=useState(0);
 const latest=useRef(lastAssistant),done=useRef(onDone),retired=useRef<Set<string>>(new Set());
 const lastThought=useRef<{job:string;thought:string;baseline:string;context:string}|null>(null);
 const prevStreamKey=useRef('');
 const retryCount=useRef(0);
 latest.current=lastAssistant;done.current=onDone;
 const context=wid+':'+cid;

 function retire(job:string){
  retired.current.add(job);
  if(retired.current.size>100)retired.current.delete(retired.current.values().next().value!);
 }

 useEffect(()=>{
  if(lastAssistant&&lastThought.current&&lastThought.current.context===context&&lastThought.current.baseline!==lastAssistant){
   const saved=lastThought.current.thought;
   lastThought.current=null;
   setCompletedThoughts(old=>old[lastAssistant]?old:{...old,[lastAssistant]:saved});
  }
  if(draft&&draft.context===context&&draft.baseline!==lastAssistant){
   if(draft.thought.trim()){
    const saved=draft.thought.trim();
    setCompletedThoughts(old=>old[lastAssistant]?old:{...old,[lastAssistant]:saved});
   }
   retire(draft.job);
   setDraft(null);
  }
 },[lastAssistant,draft,context]);

 useEffect(()=>{
  const streamKey=`${wid}:${cid}:${enabled?'1':'0'}`;
  const contextChanged=prevStreamKey.current!==streamKey;
  prevStreamKey.current=streamKey;
  if(contextChanged){
   // Only wipe live draft, retired set & cached thoughts when room/workspace/enabled changes —
   // NOT on server-initiated SSE lifetime reconnects!
   setDraft(null);
   setNotice('');
   setConnected(false);
   setCompletedThoughts({});
   lastThought.current=null;
   retired.current.clear();
   retryCount.current=0;
  }
  if(!enabled||!wid||!cid)return;
  let active=true,silentClose=false,rafId=0;
  let retryTimer:ReturnType<typeof setTimeout>|null=null;
  let doneRetryTimer:ReturnType<typeof setTimeout>|null=null;
  let pendingDelta:PendingChunk|null=null;
  let pendingThought:PendingChunk|null=null;

  function flush(){
   if(rafId){cancelAnimationFrame(rafId);rafId=0;}
   const delta=pendingDelta;
   const thought=pendingThought;
   pendingDelta=null;
   pendingThought=null;
   if(!active||(!delta&&!thought))return;
   // Guard against cross-job mixing if delta and thought arrive for different jobs in the same frame.
   const job=delta?.job||thought!.job;
   const matchingThought=thought&&thought.job===job?thought:null;
   setDraft(old=>{
    const sameJob=Boolean(old&&old.job===job);
    const baseline=sameJob?old!.baseline:latest.current;
    let nextText=sameJob?old!.text:'';
    let nextThought=sameJob?old!.thought:'';
    if(delta){
     nextText=delta.snapshot?delta.text.slice(0,16000):(nextText+delta.text).slice(0,16000);
    }
    if(matchingThought){
     nextThought=matchingThought.snapshot?matchingThought.text.slice(0,12000):(nextThought+matchingThought.text).slice(0,12000);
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
   if(value.kind==='ready'){retryCount.current=0;setConnected(true);setNotice('');}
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
   else if(value.kind==='done'){
    flush();setNotice('');retire(value.job_id);
    const finalizeDone=(attempt:number)=>{
     void done.current().then(()=>{
      if(active){setNotice('');setDraft(old=>old?.job===value.job_id?null:old);}
     }).catch(()=>{
      if(!active)return;
      if(attempt<3){
       setNotice('โหลดคำตอบที่บันทึกไม่สำเร็จ กำลังตรวจใหม่อัตโนมัติ…');
       doneRetryTimer=setTimeout(()=>{if(active)finalizeDone(attempt+1);},1500*(attempt+1));
      }else{
       setDraft(old=>old?.job===value.job_id?null:old);
       setNotice('โหลดคำตอบที่บันทึกไม่สำเร็จ กรุณารีเฟรชห้องแชทอีกครั้ง');
      }
     });
    };
    finalizeDone(0);
   }
   else if(value.kind==='stopping'||value.kind==='cancelled'){clearBuffers();retire(value.job_id);setDraft(old=>old?.job===value.job_id?null:old);setNotice(value.kind==='stopping'?'ส่งคำขอหยุดแล้ว กำลังปิดการเชื่อมต่อ AI…':'หยุดคำตอบแล้ว');if(value.kind==='cancelled')void done.current().catch(()=>{});}
   else if(value.kind==='failed'){clearBuffers();retire(value.job_id);setDraft(old=>old?.job===value.job_id?null:old);setNotice(typeof value.message==='string'?value.message:'เตรียมคำตอบไม่สำเร็จ กรุณาลองส่งข้อความอีกครั้ง');}
   else if(value.kind==='closed'){clearBuffers();silentClose=true;setConnected(false);setDraft(null);setNotice('ห้องหมดอายุหรือสิทธิ์เปลี่ยน กรุณาเปิดบทสนทนาใหม่');source.close();}
   else if(value.kind==='unavailable'){clearBuffers();setConnected(false);setNotice('แสดงคำตอบเมื่อพร้อม ระบบยังตรวจคำตอบให้อยู่');}
  }catch{}};
  source.onerror=()=>{
   if(!active||silentClose)return;
   clearBuffers();
   setConnected(false);
   setDraft(null);
   silentClose=true;
   source.close();
   retryCount.current+=1;
   if(retryCount.current>MAX_SSE_RETRIES){
    setNotice('การเชื่อมต่อแบบเรียลไทม์หยุดชั่วคราว ระบบจะดึงคำตอบให้อัตโนมัติ');
    return;
   }
   setNotice('การเชื่อมต่อสะดุด กำลังเชื่อมต่อใหม่…');
   const delayMs=Math.min(15000,1000*Math.pow(2,retryCount.current-1));
   retryTimer=setTimeout(()=>{if(active)setReconnectTick(t=>t+1);},delayMs);
  };
  const onOnline=()=>{
   if(!active)return;
   if(retryCount.current>0){
    retryCount.current=0;
    if(retryTimer){clearTimeout(retryTimer);retryTimer=null;}
    setReconnectTick(t=>t+1);
   }
  };
  window.addEventListener('online',onOnline);
  return()=>{
   active=false;silentClose=true;
   window.removeEventListener('online',onOnline);
   if(retryTimer)clearTimeout(retryTimer);
   if(doneRetryTimer)clearTimeout(doneRetryTimer);
   clearBuffers();source.close();
  };
 },[wid,cid,enabled,reconnectTick]);

 function stopPreview(job:string){retire(job);setDraft(old=>old?.job===job?null:old);setNotice('ส่งคำขอหยุดแล้ว กำลังปิดการเชื่อมต่อ AI…');}
 return {stopPreview,draft:draft?.context===context&&draft.baseline===lastAssistant?draft:null,completedThoughts,streamNotice:notice,streamConnected:connected};
}

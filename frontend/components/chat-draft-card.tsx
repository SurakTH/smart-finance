"use client";
import {useEffect,useState} from 'react';
import {Check,X,AlertTriangle,Clock,Sparkles} from 'lucide-react';
import {Button} from './ui/button';

export type PendingActionItem={kind:string;description:string;amount_satang:number;occurred_on:string;summary?:string};
export type PendingAction={
 id:string;
 code:string;
 action_type:'transaction'|'transactions'|'edit'|'reverse'|'management'|'inbox_action';
 summary:string;
 before?:string|null;
 reason?:string|null;
 items:PendingActionItem[];
 total_satang:number|null;
 expires_at:number;
 review_message_id?:string|null;
 duplicate_warnings:string[];
};
export type ClarificationState={
 field:string;
 choices:{label:string;value:string}[];
 expires_at:number;
};

const money=(satang:number)=>new Intl.NumberFormat('th-TH',{style:'currency',currency:'THB'}).format(satang/100);
const TYPE_TITLES:Record<string,string>={
 transaction:'ร่างบันทึกรายการ (รอยืนยัน)',
 transactions:'ร่างบันทึกชุดรายการ (รอยืนยัน)',
 edit:'ร่างแก้ไขรายการ (รอยืนยัน)',
 reverse:'ร่างกลับ/ยกเลิกรายการ (รอยืนยัน)',
 management:'แผนจัดการข้อมูลบัญชี (รอยืนยัน)',
 inbox_action:'ร่างจัดการ AI Inbox (รอยืนยัน)',
};
const KIND_LABELS:Record<string,string>={
 expense:'รายจ่าย',
 income:'รายรับ',
 transfer:'โอนเงิน',
 card_payment:'จ่ายบัตร',
 opening:'ยอดยกมา',
 confirm:'ยืนยัน Inbox',
 reject:'ปฏิเสธ Inbox',
};

export function ChatDraftCard({
 pendingAction,
 clarification,
 busy,
 onDecide,
 onPickChoice,
}:{
 pendingAction:PendingAction|null;
 clarification:ClarificationState|null;
 busy:boolean;
 onDecide:(actionId:string,decision:'confirm'|'cancel')=>Promise<void>;
 onPickChoice:(choice:string)=>Promise<void>;
}){
 const [nowSec,setNowSec]=useState(()=>Math.floor(Date.now()/1000));
 const expiresAt=pendingAction?.expires_at||clarification?.expires_at||0;
 useEffect(()=>{
  if(!expiresAt)return;
  setNowSec(Math.floor(Date.now()/1000));
  const timer=setInterval(()=>setNowSec(Math.floor(Date.now()/1000)),15000);
  return()=>clearInterval(timer);
 },[expiresAt]);

 if(clarification&&clarification.choices.length>0&&clarification.expires_at>nowSec){
  const label=clarification.field==='category_id'?'เลือกหมวดหมู่':clarification.field==='other_account_id'?'เลือกบัญชีปลายทาง':'เลือกบัญชี';
  return <div className="chat-quick-chips" role="region" aria-label={label}>
   <span className="quick-chips-label"><Sparkles size={14}/> {label} (แตะเพื่อเลือกทันที)</span>
   <div className="quick-chips-row">
    {clarification.choices.map(choice=>(
     <button key={choice.value} type="button" className="quick-chip" disabled={busy} onClick={()=>void onPickChoice(choice.value)}>
      {choice.label}
     </button>
    ))}
   </div>
  </div>;
 }

 if(!pendingAction)return null;
 const remainingMin=Math.max(0,Math.ceil((pendingAction.expires_at-nowSec)/60));
 const expired=pendingAction.expires_at<=nowSec;
 return <aside className={'chat-draft-card'+(expired?' is-expired':'')} aria-label="การ์ดยืนยันร่างรายการ">
  <div className="draft-card-header">
   <strong>{TYPE_TITLES[pendingAction.action_type]||'ร่างรอยืนยัน'}</strong>
   <span className="draft-card-expiry"><Clock size={14}/> {expired?'หมดอายุแล้ว':`เหลือ ~${remainingMin} นาที`}</span>
  </div>
  {pendingAction.items.length>0&&<ul className="draft-card-items">
   {pendingAction.items.slice(0,10).map((item,idx)=>(
    <li key={idx}>
     <span className="draft-item-kind">{KIND_LABELS[item.kind]||item.kind}</span>
     <span className="draft-item-desc">{item.description||'-'}</span>
     {item.occurred_on&&<span className="draft-item-date">{item.occurred_on}</span>}
     {item.amount_satang>0&&<strong className="draft-item-amount">{money(item.amount_satang)}</strong>}
    </li>
   ))}
  </ul>}
  {pendingAction.total_satang!==null&&pendingAction.items.length>1&&<div className="draft-card-total">รวมทั้งหมด <strong>{money(pendingAction.total_satang)}</strong></div>}
  {pendingAction.duplicate_warnings.length>0&&<div className="draft-card-warning" role="alert"><AlertTriangle size={15}/> <span>{pendingAction.duplicate_warnings.join(' · ')}</span></div>}
  <div className="draft-card-actions">
   <Button type="button" size="sm" disabled={busy||expired} onClick={()=>void onDecide(pendingAction.id,'confirm')}>
    <Check size={16}/> ยืนยันบันทึก
   </Button>
   <Button type="button" size="sm" variant="outline" disabled={busy||expired} onClick={()=>void onDecide(pendingAction.id,'cancel')}>
    <X size={16}/> ยกเลิก
   </Button>
  </div>
 </aside>;
}

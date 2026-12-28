"use client";
import {useEffect,useState} from 'react';
import {Check,X,AlertTriangle,Clock,Sparkles,Pencil,Trash2,Save} from 'lucide-react';
import {Button} from './ui/button';

export type AccountOption={id:string;name:string;kind:string};
export type PendingActionItem={
 kind:string;
 description:string;
 amount_satang:number;
 occurred_on:string;
 summary?:string;
 account_id?:string|null;
 account_name?:string;
 category_id?:string|null;
 category_name?:string;
 other_account_id?:string|null;
 other_account_name?:string;
};
export type PendingAction={
 id:string;
 code:string;
 action_type:'transaction'|'transactions'|'edit'|'reverse'|'management'|'inbox_action';
 editable?:boolean;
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
export type DraftPatchItem={
 description?:string;
 amount?:number;
 occurred_on?:string;
 account_id?:string;
 category_id?:string;
 other_account_id?:string;
};
export type DraftPatchBody={
 items?:DraftPatchItem[];
 remove_index?:number;
 reason?:string;
};

type EditDraftRow={
 kind:string;
 description:string;
 amount:string;
 occurred_on:string;
 account_id:string;
 category_id:string;
 other_account_id:string;
};

import {formatBaht as money,parseBahtToSatang} from '../lib/format';
const formatSatangInput=(satang:number)=>(satang%100===0?String(satang/100):(satang/100).toFixed(2));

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
 accounts=[],
 busy,
 onDecide,
 onPickChoice,
 onUpdateAction,
}:{
 pendingAction:PendingAction|null;
 clarification:ClarificationState|null;
 accounts?:AccountOption[];
 busy:boolean;
 onDecide:(actionId:string,decision:'confirm'|'cancel')=>Promise<void>;
 onPickChoice:(choice:string)=>Promise<void>;
 onUpdateAction?:(actionId:string,body:DraftPatchBody)=>Promise<void>;
}){
 const [nowSec,setNowSec]=useState(()=>Math.floor(Date.now()/1000));
 const [editing,setEditing]=useState(false);
 const [rows,setRows]=useState<EditDraftRow[]>([]);
 const [editReason,setEditReason]=useState('');
 const [editError,setEditError]=useState('');

 const expiresAt=pendingAction?.expires_at||clarification?.expires_at||0;
 useEffect(()=>{
  if(!expiresAt)return;
  setNowSec(Math.floor(Date.now()/1000));
  const timer=setInterval(()=>setNowSec(Math.floor(Date.now()/1000)),5000);
  return()=>clearInterval(timer);
 },[expiresAt]);

 useEffect(()=>{
  setEditing(false);
  setEditError('');
 },[pendingAction?.id,pendingAction?.items.length]);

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
 const canEdit=Boolean(pendingAction.editable&&onUpdateAction&&!expired&&accounts.length>0);
 const canRemoveBatch=pendingAction.action_type==='transactions'&&pendingAction.items.length>1&&Boolean(onUpdateAction&&!expired);

 function openEdit(){
  if(!pendingAction)return;
  setRows(pendingAction.items.map(item=>({
   kind:item.kind,
   description:item.description||'',
   amount:formatSatangInput(item.amount_satang||0),
   occurred_on:item.occurred_on||'',
   account_id:item.account_id||'',
   category_id:item.category_id||'',
   other_account_id:item.other_account_id||'',
  })));
  setEditReason(pendingAction.reason||'');
  setEditError('');
  setEditing(true);
 }

 function updateRow(idx:number,patch:Partial<EditDraftRow>){
  setRows(old=>old.map((row,i)=>i===idx?{...row,...patch}:row));
 }

 async function saveEdit(){
  if(!pendingAction||!onUpdateAction)return;
  const payloadItems:DraftPatchItem[]=[];
  for(let i=0;i<rows.length;i++){
   const row=rows[i];
   const desc=row.description.trim();
   if(!desc){setEditError(`รายการที่ ${i+1}: กรุณาระบุรายละเอียด`);return;}
   const satang=parseBahtToSatang(row.amount);
   if(satang===null){setEditError(`รายการที่ ${i+1}: จำนวนเงินต้องมากกว่า 0 และมีทศนิยมไม่เกิน 2 ตำแหน่ง`);return;}
   if(!/^\d{4}-\d{2}-\d{2}$/.test(row.occurred_on)){setEditError(`รายการที่ ${i+1}: กรุณาระบุวันที่ให้ถูกต้อง`);return;}
   const item:DraftPatchItem={description:desc,amount:satang,occurred_on:row.occurred_on};
   if(row.account_id)item.account_id=row.account_id;
   if((row.kind==='income'||row.kind==='expense')&&row.category_id)item.category_id=row.category_id;
   if((row.kind==='transfer'||row.kind==='card_payment')&&row.other_account_id)item.other_account_id=row.other_account_id;
   payloadItems.push(item);
  }
  setEditError('');
  try{
   const body:DraftPatchBody={items:payloadItems};
   if(pendingAction.action_type==='edit'&&editReason.trim())body.reason=editReason.trim();
   await onUpdateAction(pendingAction.id,body);
   setEditing(false);
  }catch(e){
   setEditError(e instanceof Error?e.message:'แก้ไขร่างไม่สำเร็จ');
  }
 }

 async function removeBatchItem(idx:number){
  if(!pendingAction||!onUpdateAction)return;
  setEditError('');
  try{
   await onUpdateAction(pendingAction.id,{remove_index:idx});
  }catch(e){
   setEditError(e instanceof Error?e.message:'ลบรายการไม่สำเร็จ');
  }
 }

 return <aside className={'chat-draft-card'+(expired?' is-expired':'')} aria-label="การ์ดยืนยันร่างรายการ">
  <div className="draft-card-header">
   <strong>{TYPE_TITLES[pendingAction.action_type]||'ร่างรอยืนยัน'}</strong>
   <span className="draft-card-expiry"><Clock size={14}/> {expired?'หมดอายุแล้ว':`เหลือ ~${remainingMin} นาที`}</span>
  </div>
  {editing?(
   <div className="draft-edit-form" aria-label="แก้ไขร่างรายการ">
    {rows.map((row,idx)=>{
     const orig=pendingAction.items[idx];
     const walletOptions=accounts.filter(a=>row.kind==='expense'||row.kind==='opening'?['asset','liability'].includes(a.kind):a.kind==='asset');
     const categoryOptions=accounts.filter(a=>a.kind===row.kind);
     const destOptions=accounts.filter(a=>a.kind===(row.kind==='transfer'?'asset':'liability'));
     const missingWallet=row.account_id&&!walletOptions.some(a=>a.id===row.account_id);
     const missingCat=row.category_id&&!categoryOptions.some(a=>a.id===row.category_id);
     const missingDest=row.other_account_id&&!destOptions.some(a=>a.id===row.other_account_id);
     const num=idx+1;
     return <div key={idx} className="draft-edit-row">
      {rows.length>1&&<div className="draft-edit-row-title">รายการที่ {num} · {KIND_LABELS[row.kind]||row.kind}</div>}
      <div className="draft-edit-grid">
       <label>รายละเอียด<input type="text" aria-label={`รายละเอียดรายการที่ ${num}`} maxLength={300} value={row.description} disabled={busy} onChange={e=>updateRow(idx,{description:e.target.value})}/></label>
       <label>จำนวนเงิน (บาท)<input type="text" aria-label={`จำนวนเงินรายการที่ ${num}`} inputMode="decimal" value={row.amount} disabled={busy} onChange={e=>updateRow(idx,{amount:e.target.value})}/></label>
       <label>วันที่<input type="date" aria-label={`วันที่รายการที่ ${num}`} value={row.occurred_on} disabled={busy} onChange={e=>updateRow(idx,{occurred_on:e.target.value})}/></label>
       <label>บัญชี<select aria-label={`บัญชีรายการที่ ${num}`} value={row.account_id} disabled={busy} onChange={e=>updateRow(idx,{account_id:e.target.value})}>
        {!row.account_id&&<option value="">เลือกบัญชี</option>}
        {missingWallet&&<option value={row.account_id}>{orig?.account_name||row.account_id}</option>}
        {walletOptions.map(a=><option key={a.id} value={a.id}>{a.name}</option>)}
       </select></label>
       {(row.kind==='income'||row.kind==='expense')&&<label>หมวดหมู่<select aria-label={`หมวดหมู่รายการที่ ${num}`} value={row.category_id} disabled={busy} onChange={e=>updateRow(idx,{category_id:e.target.value})}>
        {!row.category_id&&<option value="">เลือกหมวดหมู่</option>}
        {missingCat&&<option value={row.category_id}>{orig?.category_name||row.category_id}</option>}
        {categoryOptions.map(a=><option key={a.id} value={a.id}>{a.name}</option>)}
       </select></label>}
       {(row.kind==='transfer'||row.kind==='card_payment')&&<label>ปลายทาง<select aria-label={`บัญชีปลายทางรายการที่ ${num}`} value={row.other_account_id} disabled={busy} onChange={e=>updateRow(idx,{other_account_id:e.target.value})}>
        {!row.other_account_id&&<option value="">เลือกบัญชีปลายทาง</option>}
        {missingDest&&<option value={row.other_account_id}>{orig?.other_account_name||row.other_account_id}</option>}
        {destOptions.map(a=><option key={a.id} value={a.id}>{a.name}</option>)}
       </select></label>}
      </div>
     </div>;
    })}
    {pendingAction.action_type==='edit'&&<label className="draft-edit-reason">เหตุผลการแก้ไข<input type="text" maxLength={300} value={editReason} disabled={busy} onChange={e=>setEditReason(e.target.value)}/></label>}
    {editError&&<p className="draft-card-warning" role="alert"><AlertTriangle size={15}/> <span>{editError}</span></p>}
    <div className="draft-card-actions">
     <Button type="button" size="sm" disabled={busy} onClick={()=>void saveEdit()}><Save size={15}/> บันทึกการแก้</Button>
     <Button type="button" size="sm" variant="outline" disabled={busy} onClick={()=>{setEditing(false);setEditError('');}}>ยกเลิกการแก้</Button>
    </div>
   </div>
  ):(
   <>
    {pendingAction.items.length>0&&<ul className="draft-card-items">
     {pendingAction.items.slice(0,10).map((item,idx)=>{
      const meta=[item.account_name,item.category_name||item.other_account_name].filter(Boolean).join(' → ');
      return <li key={idx}>
       <span className="draft-item-kind" data-kind={item.kind}>{KIND_LABELS[item.kind]||item.kind}</span>
       <div className="draft-item-main">
        <span className="draft-item-desc">{item.description||'-'}</span>
        {meta&&<small className="draft-item-meta">{meta}</small>}
       </div>
       <div className="draft-item-right">
        {item.occurred_on&&<span className="draft-item-date">{item.occurred_on}</span>}
        {item.amount_satang>0&&<strong className="draft-item-amount">{money(item.amount_satang)}</strong>}
        {canRemoveBatch&&<button type="button" className="draft-item-remove" aria-label={`ลบรายการที่ ${idx+1}`} title="ลบรายการนี้" disabled={busy} onClick={()=>void removeBatchItem(idx)}><Trash2 size={15}/></button>}
       </div>
      </li>;
     })}
    </ul>}
    {pendingAction.items.length>10&&<p className="muted small">แสดง 10 รายการแรก จากทั้งหมด {pendingAction.items.length} รายการ</p>}
    {pendingAction.total_satang!==null&&pendingAction.items.length>1&&<div className="draft-card-total">รวมทั้งหมด <strong>{money(pendingAction.total_satang)}</strong></div>}
    {pendingAction.duplicate_warnings.length>0&&<div className="draft-card-warning" role="alert"><AlertTriangle size={15}/> <span>{pendingAction.duplicate_warnings.join(' · ')}</span></div>}
    {editError&&<p className="draft-card-warning" role="alert"><AlertTriangle size={15}/> <span>{editError}</span></p>}
    <div className="draft-card-actions">
     <Button type="button" size="sm" disabled={busy||expired} onClick={()=>void onDecide(pendingAction.id,'confirm')}>
      <Check size={16}/> ยืนยันบันทึก
     </Button>
     {canEdit&&<Button type="button" size="sm" variant="outline" disabled={busy} onClick={openEdit}>
      <Pencil size={15}/> แก้ไข
     </Button>}
     <Button type="button" size="sm" variant="outline" disabled={busy||expired} onClick={()=>void onDecide(pendingAction.id,'cancel')}>
      <X size={16}/> ยกเลิก
     </Button>
    </div>
   </>
  )}
 </aside>;
}

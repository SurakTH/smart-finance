"use client";
import {useRef,useState} from 'react';
import Link from 'next/link';
import {FileUp,CheckCircle2,AlertCircle,ArrowRight,Lock} from 'lucide-react';
import {Button} from './ui/button';
import {memberRequest as request} from './members';
import {notifyUnauthorized} from '../lib/api';
import {StatementReconciliation} from './statement-reconciliation';
type Account={id:string;name:string;kind:string};
type Row={index:number;line:number;description:string;occurred_on?:string;kind?:string;amount?:number;balance?:number|null;balance_error?:string;category_id?:string|null;error?:string;duplicate:string};
type Preview={id:string;rows:Row[];account_id:string;expires_at:number};
import {formatBaht as money} from '../lib/format';
const labels:Record<string,string>={date:'วันที่',description:'รายละเอียด',amount:'จำนวนเงิน (+ รับ / − จ่าย)',debit:'เงินออก / Debit',credit:'เงินเข้า / Credit',kind:'ประเภท (ถ้ามี)',category:'หมวดหมู่ (ถ้ามี)',reference:'รหัสอ้างอิงธนาคาร (ถ้ามี)',balance:'ยอดคงเหลือ (ถ้ามี)'};
const detectExt=(file:File|null)=>{
 if(!file)return '';
 const name=file.name.toLowerCase();
 if(name.endsWith('.xlsx'))return 'xlsx';
 if(name.endsWith('.pdf'))return 'pdf';
 return 'csv';
};
export function StatementImportPage({wid,accounts,onChanged}:{wid:string;accounts:Account[];onChanged:()=>Promise<void>}){
 const [file,setFile]=useState<File|null>(null),
  [fileType,setFileType]=useState<'csv'|'xlsx'|'pdf'|''>(''),
  [encoding,setEncoding]=useState('utf-8-sig'),
  [sheets,setSheets]=useState<string[]>([]),
  [selectedSheet,setSelectedSheet]=useState(''),
  [headerRow,setHeaderRow]=useState(''),
  [pdfPassword,setPdfPassword]=useState(''),
  [needsPassword,setNeedsPassword]=useState(false),
  [sampleRows,setSampleRows]=useState<Record<string,string>[]>([]),
  [dateFormat,setDateFormat]=useState('iso'),
  [account,setAccount]=useState(''),
  [columns,setColumns]=useState<string[]>([]),
  [mapping,setMapping]=useState<Record<string,string>>({}),
  [count,setCount]=useState(0),
  [mode,setMode]=useState('split'),
  [preview,setPreview]=useState<Preview|null>(null),
  [selected,setSelected]=useState<Record<number,boolean>>({}),
  [categories,setCategories]=useState<Record<number,string>>({}),
  [duplicates,setDuplicates]=useState<Record<number,boolean>>({}),
  [busy,setBusy]=useState(false),
  [error,setError]=useState(''),
  [result,setResult]=useState<{imported:number;skipped:number}|null>(null),
  [confirm,setConfirm]=useState(false);
 const generation=useRef(0);
 const [ledgerRevision, setLedgerRevision] = useState(0);
 const base=`/workspaces/${wid}/imports`;

 async function upload(path:string,data:FormData){
  const r=await fetch('/api'+base+path,{method:'POST',headers:{'X-SF-Request':'1'},body:data});
  const body=await r.json().catch(()=>({}));
  if(!r.ok){
   if(r.status===401)notifyUnauthorized();
   const detail=body?.detail;
   if(detail&&typeof detail==='object'){
    const err=new Error(typeof detail.message==='string'?detail.message:'อ่านไฟล์ไม่ได้') as Error & {needsPassword?:boolean;sheets?:string[];selectedSheet?:string};
    err.needsPassword=Boolean(detail.needs_password);
    if(Array.isArray(detail.sheets))err.sheets=detail.sheets;
    if(typeof detail.selected_sheet==='string')err.selectedSheet=detail.selected_sheet;
    throw err;
   }
   throw new Error(typeof detail==='string'?detail:'อ่านไฟล์ไม่ได้');
  }
  return body;
 }

 function appendParserOptions(form:FormData,opts:{enc?:string;sheet?:string;hdr?:string;pwd?:string}={}){
  form.set('encoding',opts.enc??encoding);
  const sh=opts.sheet??selectedSheet;
  if(sh)form.set('sheet',sh);
  const hr=(opts.hdr??headerRow).trim();
  if(hr&&/^\d+$/.test(hr))form.set('header_row',hr);
  const pw=opts.pwd??pdfPassword;
  if(pw)form.set('pdf_password',pw);
 }

 async function inspect(next:File|null,opts:{enc?:string;sheet?:string;hdr?:string;pwd?:string;resetMeta?:boolean}={}){
  const epoch=++generation.current;
  setFile(next);setPreview(null);setResult(null);setColumns([]);setSampleRows([]);setError('');setConfirm(false);setNeedsPassword(false);
  if(opts.resetMeta){
   setSheets([]);setSelectedSheet('');setHeaderRow('');setPdfPassword('');
  }
  if(!next){setFileType('');return;}
  const ext=detectExt(next);
  setFileType(ext as 'csv'|'xlsx'|'pdf');
  const maxBytes=ext==='csv'?2*1024*1024:5*1024*1024;
  if(next.size>maxBytes){
   setError(ext==='csv'?'ไฟล์ CSV ต้องไม่เกิน 2 MB':'ไฟล์ XLSX/PDF ต้องไม่เกิน 5 MB');
   return;
  }
  setBusy(true);
  try{
   const form=new FormData();
   form.set('file',next);
   appendParserOptions(form,opts);
   const body=await upload('/columns',form);
   if(epoch!==generation.current)return;
   setFileType(body.file_type||ext);
   setSheets(Array.isArray(body.sheets)?body.sheets:[]);
   setSelectedSheet(body.selected_sheet||'');
   setHeaderRow(body.header_row?String(body.header_row):'');
   setSampleRows(Array.isArray(body.sample_rows)?body.sample_rows:[]);
   setColumns(body.columns);
   setMapping(body.suggested);
   setCount(body.count);
   setDateFormat(body.date_format);
   setMode(body.suggested.debit||body.suggested.credit?'split':'signed');
  }catch(e){
   if(epoch===generation.current){
    const err=e as Error & {needsPassword?:boolean;sheets?:string[];selectedSheet?:string};
    if(err.needsPassword)setNeedsPassword(true);
    if(err.sheets&&err.sheets.length>0){
     setSheets(err.sheets);
     setSelectedSheet(err.selectedSheet||err.sheets[0]||'');
    }
    setError(err.message);
   }
  }finally{
   if(epoch===generation.current)setBusy(false);
  }
 }

 async function build(){
  if(!file)return;
  const epoch=++generation.current;
  setBusy(true);setError('');
  try{
   const form=new FormData();
   form.set('file',file);
   form.set('account_id',account);
   form.set('date_format',dateFormat);
   form.set('mapping',JSON.stringify({...mapping,...(mode==='signed'?{debit:'',credit:''}:{amount:'',kind:''})}));
   appendParserOptions(form);
   const p:Preview=await upload('/preview',form);
   if(epoch!==generation.current)return;
   setPreview(p);
   setSelected(Object.fromEntries(p.rows.map(r=>[r.index,!r.error&&r.duplicate==='new'])));
   setCategories(Object.fromEntries(p.rows.map(r=>[r.index,r.category_id||''])));
   setDuplicates({});
   setConfirm(false);
  }catch(e){
   if(epoch===generation.current)setError((e as Error).message);
  }finally{
   if(epoch===generation.current)setBusy(false);
  }
 }

 const chosen=preview?.rows.filter(r=>selected[r.index])||[];
 const total=(kind:string)=>chosen.filter(r=>r.kind===kind).reduce((n,r)=>n+(r.amount||0),0);
 const ready=chosen.length>0&&chosen.every(r=>categories[r.index]&&(!['possible'].includes(r.duplicate)||duplicates[r.index]));

 async function save(){
  if(!preview||!ready)return;
  setBusy(true);setError('');
  try{
   const r=await request<{imported:number;skipped:number}>(base+'/'+preview.id+'/confirm','POST',{rows:chosen.map(r=>({index:r.index,category_id:categories[r.index],allow_duplicate:!!duplicates[r.index]}))});
   setResult(r);setLedgerRevision(revision=>revision+1);setConfirm(false);await onChanged();
  }catch(e){
   setError((e as Error).message);
  }finally{
   setBusy(false);
  }
 }

 return <div className="statement-import"><div className="import-intro"><FileUp size={28}/><div><h2>จาก statement สู่รายการเงิน</h2><p>รองรับ CSV, XLSX และ PDF แบบมีข้อความ → จับคู่คอลัมน์ → ตรวจรายการ → ยืนยันบันทึก โดยไม่เรียก AI หรือใช้ token</p></div></div>
 {error&&<p className="error" role="alert">{error}</p>}
 {result?<section className="panel import-success" role="status"><CheckCircle2 size={32}/><h2>บันทึกแล้ว {result.imported} รายการ</h2><p>ข้ามรายการที่เคยนำเข้าแล้ว {result.skipped} รายการ</p><Link href="/transactions">ดูรายการที่บันทึก <ArrowRight size={16}/></Link><Button variant="outline" onClick={()=>{setResult(null);setPreview(null);setFile(null);setFileType('');setColumns([]);setSheets([]);setSelectedSheet('');setHeaderRow('');setPdfPassword('');setSampleRows([]);}}>นำเข้าไฟล์ถัดไป</Button></section>:<>
 {!preview?<section className="panel"><h3>1. เลือกบัญชีและไฟล์</h3><p className="muted">รองรับ CSV (≤ 2 MB), Excel .xlsx (≤ 5 MB) และ e-Statement .pdf แบบมีข้อความ (≤ 5 MB / 30 หน้า) สูงสุด 500 รายการต่อไฟล์</p>
 <div className="form-grid">
  <label>บัญชีที่นำเข้า<select aria-label="บัญชีสำหรับนำเข้า" value={account} disabled={busy} onChange={e=>setAccount(e.target.value)}><option value="">เลือกบัญชี</option>{accounts.filter(a=>a.kind==='asset').map(a=><option key={a.id} value={a.id}>{a.name}</option>)}</select></label>
  {fileType!=='xlsx'&&fileType!=='pdf'&&<label>การเข้ารหัสไฟล์ (CSV)<select aria-label="การเข้ารหัสไฟล์" value={encoding} disabled={busy} onChange={e=>{setEncoding(e.target.value);if(file)inspect(file,{enc:e.target.value});}}><option value="utf-8-sig">UTF-8 (ทั่วไป)</option><option value="cp874">Thai Windows-874</option></select></label>}
 </div>
 <label className="import-file">ไฟล์ CSV / XLSX / PDF<input type="file" accept=".csv,.xlsx,.pdf,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,application/pdf" disabled={busy} onChange={e=>{const chosenFile=e.target.files?.[0]||null;e.target.value='';void inspect(chosenFile,{resetMeta:true});}}/></label>
 {(fileType==='pdf'||needsPassword)&&file&&<div className={'import-password-box'+(needsPassword?' needs-attention':'')}>
  <label><span style={{display:'inline-flex',alignItems:'center',gap:5}}><Lock size={14}/> รหัสผ่าน PDF (ถ้ามี · ไม่เก็บลงระบบ)</span><input type="password" aria-label="รหัสผ่าน PDF" autoComplete="off" value={pdfPassword} disabled={busy} onChange={e=>setPdfPassword(e.target.value)} placeholder="กรอกเฉพาะไฟล์ e-Statement ที่ล็อกรหัส"/></label>
  <Button type="button" variant="outline" disabled={busy} onClick={()=>void inspect(file,{pwd:pdfPassword})}>{busy?'กำลังเปิด…':'เปิดอ่าน PDF'}</Button>
 </div>}
 {(fileType==='xlsx'||fileType==='pdf')&&file&&(columns.length>0||sheets.length>1)&&<div className="form-grid">
  {fileType==='xlsx'&&sheets.length>1&&<label>เลือกชีต (Sheet)<select aria-label="เลือกชีต Excel" value={selectedSheet} disabled={busy} onChange={e=>{setSelectedSheet(e.target.value);void inspect(file,{sheet:e.target.value,hdr:''});}}>{sheets.map(s=><option key={s} value={s}>{s}</option>)}</select></label>}
  {columns.length>0&&<label>แถวหัวตาราง (แก้ได้ถ้าอ่านผิดแถว)<div style={{display:'flex',gap:8}}><input type="number" min={1} aria-label="แถวหัวตาราง" value={headerRow} disabled={busy} onChange={e=>setHeaderRow(e.target.value)}/><Button type="button" variant="outline" disabled={busy||!headerRow.trim()} onClick={()=>void inspect(file,{hdr:headerRow})}>อ่านใหม่</Button></div></label>}
 </div>}
 <details className="import-example"><summary>ตัวอย่างไฟล์ที่รองรับ</summary><pre>{'วันที่,รายละเอียด,เงินออก,เงินเข้า,หมวดหมู่\n20/10/2569,กาแฟ,80,,อาหารและเครื่องดื่ม\n20/10/2569,เงินเดือน,,30000,เงินเดือน'}</pre><p>ไฟล์ CSV ต้องเริ่มด้วยชื่อคอลัมน์ ส่วนไฟล์ .xlsx และ .pdf ระบบจะช่วยข้ามหัวกระดาษธนาคารและหาแถวหัวตารางให้อัตโนมัติ วันที่รองรับ ค.ศ./พ.ศ. และจำนวนเงินเป็นบาท</p></details>
 {columns.length>0&&<><h3>2. จับคู่คอลัมน์ · {count} รายการ</h3>
 {sampleRows.length>0&&<div className="import-sample-wrap" aria-label="ตัวอย่างข้อมูล 3 แถวแรก"><table><thead><tr>{columns.map((c,ci)=><th key={`${ci}:${c}`}>{c}</th>)}</tr></thead><tbody>{sampleRows.map((row,i)=><tr key={i}>{columns.map((c,ci)=><td key={`${ci}:${c}`}>{row[c]||''}</td>)}</tr>)}</tbody></table></div>}
 <div className="form-grid"><label>รูปแบบวันที่<select aria-label="รูปแบบวันที่" value={dateFormat} onChange={e=>setDateFormat(e.target.value)}><option value="iso">ปี-เดือน-วัน (2026-10-20)</option><option value="dmy">วัน/เดือน/ปี (20/10/2569)</option></select></label><label>รูปแบบจำนวนเงิน<select aria-label="รูปแบบจำนวนเงิน" value={mode} onChange={e=>setMode(e.target.value)}><option value="split">แยกเงินเข้า / เงินออก</option><option value="signed">คอลัมน์เดียว: บวก = รับ ลบ = จ่าย</option></select></label>{Object.entries(labels).filter(([k])=>mode==='split'?!['amount','kind'].includes(k):!['debit','credit'].includes(k)).map(([key,label])=><label key={key}>{label}<select aria-label={'คอลัมน์ '+label} value={mapping[key]||''} onChange={e=>setMapping({...mapping,[key]:e.target.value})}><option value="">ไม่ใช้คอลัมน์นี้</option>{columns.map((c,ci)=><option key={`${ci}:${c}`} value={c}>{c}</option>)}</select></label>)}</div><p className="import-warning"><AlertCircle size={18}/>รายการโอนระหว่างบัญชีและจ่ายบัตรอาจดูเหมือนรายรับ/รายจ่าย กรุณานำออกก่อนบันทึกเพื่อไม่ให้นับซ้ำ</p><Button disabled={busy||!account} onClick={build}>{busy?'กำลังอ่านไฟล์…':'ตรวจรายการก่อนบันทึก'}</Button></>}
 </section>:<section className="panel"><div className="ai-section-heading"><div><h3>3. ตรวจรายการก่อนบันทึก</h3><p className="muted">{accounts.find(a=>a.id===preview.account_id)?.name} · เลือกแล้ว {chosen.length} จาก {preview.rows.length} รายการ · ตัวอย่างหมดอายุ {new Date(preview.expires_at*1000).toLocaleTimeString('th-TH',{hour:'2-digit',minute:'2-digit'})}</p></div><Button variant="outline" disabled={busy} onClick={()=>{setPreview(null);setConfirm(false);}}>กลับไปแก้คอลัมน์</Button></div><p>เงินเข้า <strong>{money(total('income'))}</strong> · เงินออก <strong>{money(total('expense'))}</strong></p><label>กำหนดหมวดให้รายการที่เลือก<select aria-label="กำหนดหมวดทั้งชุด" disabled={busy||confirm} defaultValue="" onChange={e=>{const c=accounts.find(a=>a.id===e.target.value);if(c)setCategories(old=>({...old,...Object.fromEntries(chosen.filter(r=>r.kind===c.kind).map(r=>[r.index,c.id]))}));e.target.value='';}}><option value="">เลือกหมวด (ใช้เฉพาะประเภทที่ตรงกัน)</option>{accounts.filter(a=>['income','expense'].includes(a.kind)).map(a=><option key={a.id} value={a.id}>{a.kind==='income'?'รับ':'จ่าย'} · {a.name}</option>)}</select></label>
 <div className="import-table-wrap"><table className="import-table"><thead><tr><th>เลือก</th><th>วันที่ / รายละเอียด</th><th>จำนวนเงิน</th><th>หมวดหมู่</th></tr></thead><tbody>{preview.rows.map(r=><tr key={r.index} className={r.error?'import-invalid':''}><td><input type="checkbox" aria-label={'นำเข้าแถว '+r.line} checked={!!selected[r.index]} disabled={busy||confirm||!!r.error||r.duplicate==='imported'} onChange={e=>{setSelected({...selected,[r.index]:e.target.checked});setConfirm(false);}}/></td><td><small>แถว {r.line} · {r.occurred_on||'วันที่ไม่ถูกต้อง'}</small><strong>{r.description}</strong>{r.error&&<span className="expense">{r.error}</span>}{r.duplicate==='imported'&&<span>เคยนำเข้าแล้ว · ข้าม</span>}{r.duplicate==='possible'&&<label className="import-duplicate"><input type="checkbox" aria-label={'อนุญาตรายการอาจซ้ำแถว '+r.line} checked={!!duplicates[r.index]} disabled={busy||confirm} onChange={e=>{setDuplicates({...duplicates,[r.index]:e.target.checked});setConfirm(false);}}/>อาจซ้ำกับรายการเดิม · ยืนยันว่าเป็นคนละรายการ</label>}</td><td className={r.kind==='expense'?'expense':'income'}>{r.amount?`${r.kind==='expense'?'−':'+'}${money(r.amount)}`:'—'}</td><td>{!r.error&&r.duplicate!=='imported'&&<select aria-label={'หมวดแถว '+r.line} disabled={busy||confirm} value={categories[r.index]||''} onChange={e=>{setCategories({...categories,[r.index]:e.target.value});setConfirm(false);}}><option value="">เลือกหมวด</option>{accounts.filter(a=>a.kind===r.kind).map(a=><option key={a.id} value={a.id}>{a.name}</option>)}</select>}</td></tr>)}</tbody></table></div>
 {!ready&&<p className="muted">เลือกอย่างน้อยหนึ่งรายการ ระบุหมวดให้ครบ และตรวจรายการที่อาจซ้ำ</p>}
 {confirm?<div className="import-confirm"><h3>ยืนยันนำเข้า {chosen.length} รายการ?</h3><p>บัญชี {accounts.find(a=>a.id===preview.account_id)?.name} · รับ {money(total('income'))} · จ่าย {money(total('expense'))}</p><Button variant="outline" disabled={busy} onClick={()=>setConfirm(false)}>ตรวจอีกครั้ง</Button><Button disabled={busy||!ready} onClick={save}>{busy?'กำลังบันทึก…':'ยืนยันและบันทึกทั้งชุด'}</Button></div>:<Button disabled={busy||!ready} onClick={()=>setConfirm(true)}>ทวนก่อนบันทึก {chosen.length} รายการ</Button>}
 </section>}</>}
 <StatementReconciliation wid={wid} accounts={accounts} preview={preview} ledgerRevision={ledgerRevision}/>
 </div>;
}

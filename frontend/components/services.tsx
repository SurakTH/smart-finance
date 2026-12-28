"use client";
import {useEffect,useState} from 'react';
import Link from 'next/link';
import {LayoutDashboard,ArrowLeftRight,Wallet,Tags,ChartPie,Sparkles,Inbox,Settings,Send,SlidersHorizontal,ArrowUpRight,Search,X,Plus,Download,Target,Repeat2,Users,Pin} from 'lucide-react';
import {Button} from './ui/button';
import {formatBaht as money} from '../lib/format';
export type ManagedAccount={id:string;name:string;kind:string;balance:number};
const PIN_STORAGE_KEY='sf-pinned-services-v1';

export function ServicesHub({accounts,pending,owner,onAdd}:{accounts:ManagedAccount[];pending:number;owner:boolean;onAdd:()=>void}){
 const [query,setQuery]=useState('');
 const [pinnedIds,setPinnedIds]=useState<string[]>([]);
 useEffect(()=>{
  try{
   const raw=window.localStorage.getItem(PIN_STORAGE_KEY);
   if(!raw)return;
   const parsed=JSON.parse(raw);
   if(Array.isArray(parsed))setPinnedIds(parsed.filter((v):v is string=>typeof v==='string'));
  }catch{}
 },[]);
 const togglePin=(id:string)=>{
  setPinnedIds(old=>{
   const next=old.includes(id)?old.filter(x=>x!==id):[...old,id];
   try{window.localStorage.setItem(PIN_STORAGE_KEY,JSON.stringify(next));}catch{}
   return next;
  });
 };
 const services=[
  {id:'imports',group:'ดูแลการเงิน',title:'นำเข้า statement',detail:'นำเข้า CSV, XLSX หรือ PDF เลือกคอลัมน์ ตรวจซ้ำ และยืนยันทั้งชุดก่อนบันทึก',href:'/imports',icon:Download,tone:'sage',meta:'CSV · XLSX · PDF · ไม่ใช้ token AI'},
  {id:'overview',group:'ดูแลการเงิน',title:'ภาพรวมรายเดือน',detail:'ดูรายรับ รายจ่าย และแนวโน้ม แยกตามเดือนที่เลือก',href:'/',icon:LayoutDashboard,tone:'sage',meta:'รายงานและกราฟ'},
  {id:'insights',group:'ดูแลการเงิน',title:'วิเคราะห์',detail:'สรุปง่าย ๆ เปรียบเทียบช่วงวัน ดูหมวด บัญชี และแนวโน้ม',href:'/insights',icon:ChartPie,tone:'sage',meta:'ค่าเฉลี่ย · อันดับ · เปรียบเทียบ'},
  {id:'transactions',group:'ดูแลการเงิน',title:'รายการเงิน',detail:'ค้นหา เลือกช่วงวัน และกรองรายการจากทุกบัญชี',href:'/transactions',icon:ArrowLeftRight,tone:'sand',meta:'รายรับ · รายจ่าย · โอน · จ่ายบัตร'},
  {id:'accounts',group:'ดูแลการเงิน',title:'บัญชี',detail:'ดูเงินคงเหลือ กระเป๋าเงิน และยอดบัตรเครดิต',href:'/accounts',icon:Wallet,tone:'sage',meta:`${accounts.filter(a=>['asset','liability'].includes(a.kind)).length} บัญชี`},
  {id:'categories',group:'ดูแลการเงิน',title:'หมวดหมู่',detail:'จัดหมวดรายรับและรายจ่ายให้รู้ว่าเงินไปกับอะไร',href:'/categories',icon:Tags,tone:'rose',meta:`${accounts.filter(a=>['income','expense'].includes(a.kind)).length} หมวดหมู่`},
  {id:'budgets',group:'ดูแลการเงิน',title:'งบประมาณ',detail:'ตั้งวงเงินรายเดือน ดูเงินที่เหลือ และหมวดที่ใกล้เต็มงบ',href:'/budgets',icon:ChartPie,tone:'sage',meta:'วงเงินรายหมวด · ยอดใช้จริง'},
  {id:'goals',group:'ดูแลการเงิน',title:'เป้าหมายออม',detail:'ตั้งเป้า จัดสรรเงินในแผน และติดตามความคืบหน้า',href:'/goals',icon:Target,tone:'sage',meta:'แผนออม · ประวัติการจัดสรร'},
  {id:'recurring',group:'ดูแลการเงิน',title:'รายการประจำ',detail:'ตั้งรอบรายรับรายจ่าย แล้วตรวจสอบใน Inbox ก่อนลงบัญชี',href:'/recurring',icon:Repeat2,tone:'sand',meta:'รายวัน · รายสัปดาห์ · รายเดือน'},
  {id:'export',group:'ดูแลการเงิน',title:'ส่งออกข้อมูล',detail:'เลือกช่วงวันและตัวกรอง แล้วดาวน์โหลดรายการเงินเป็น CSV',href:'/transactions?export=1',icon:Download,tone:'sand',meta:'CSV · Excel · ประวัติแก้ไข'},
  {id:'assistant',group:'ผู้ช่วยของคุณ',title:'แชท AI',detail:'ถามยอดใช้จ่าย ดูรายการย้อนหลัง หรือส่งรูปสลิป',href:'/assistant',icon:Sparkles,tone:'sage',meta:'สนทนาส่วนตัว · แนบรูปได้'},
  {id:'inbox',group:'ผู้ช่วยของคุณ',title:'AI Inbox',detail:'ส่งข้อความหรือรูป แล้วตรวจข้อเสนอก่อนบันทึก',href:'/inbox',icon:Inbox,tone:'sand',meta:pending?`${pending} ข้อเสนอรอตรวจสอบ`:'ยังไม่มีข้อเสนอรอตรวจสอบ'},
  {id:'members',group:'จัดการพื้นที่ของคุณ',title:'สมาชิกและคำเชิญ',detail:'ดูสมาชิก ชวนคนที่ไว้ใจ และจัดการสิทธิ์ในพื้นที่',href:'/members',icon:Users,tone:'sage',meta:'เจ้าของพื้นที่ · สมาชิก'},
  {id:'workspaces',group:'จัดการพื้นที่ของคุณ',title:'จัดการพื้นที่ทำงาน',detail:'สร้างหรือเปลี่ยนชื่อ workspace เก็บเข้าคลัง กู้คืน และชวนเพื่อนสร้างบัญชีส่วนตัว',href:'/workspaces',icon:Settings,tone:'sage',meta:'ตั้งค่า'},
  {id:'telegram',group:'จัดการพื้นที่ของคุณ',title:'เชื่อม Telegram',detail:'เชื่อมบอตสำหรับส่งข้อความและสลิปเข้าระบบ',href:'/settings#telegram-settings',icon:Send,tone:'sand',meta:'ต้องตั้งค่าบอตบนเซิร์ฟเวอร์'},
  {id:'ai-memory',group:'จัดการพื้นที่ของคุณ',title:'ความจำส่วนตัว AI',detail:'เลือกบัญชีเริ่มต้นและหมวดที่ใช้บ่อย เฉพาะคุณในพื้นที่นี้',href:'/ai-settings',icon:Sparkles,tone:'sage',meta:'แก้ไขหรือปิดได้'},
  ...(owner?[{id:'ai-providers',group:'จัดการพื้นที่ของคุณ',title:'ผู้ให้บริการ AI',detail:'จัดการโมเดล งานที่ใช้ และลำดับการสำรอง',href:'/ai-settings',icon:SlidersHorizontal,tone:'rose',meta:'สำหรับเจ้าของพื้นที่'}]:[]),
 ];
 const filtered=services.filter(s=>(s.title+' '+s.detail+' '+s.meta).toLocaleLowerCase().includes(query.trim().toLocaleLowerCase()));
 const pinnedSet=new Set(pinnedIds);
 const pinnedRows=pinnedIds.map(id=>filtered.find(s=>s.id===id)).filter((s):s is (typeof services)[number]=>Boolean(s));
 const unpinnedFiltered=filtered.filter(s=>!pinnedSet.has(s.id));
 const renderCard=(s:(typeof services)[number],isPinned:boolean)=>(
  <div className="service-card-wrap" key={s.id}>
   <Link className="service-card" href={s.href}><span className={'service-icon '+s.tone}><s.icon size={23}/></span><ArrowUpRight className="service-arrow" size={18}/><h3>{s.title}</h3><p>{s.detail}</p><span className="service-meta">{s.meta}</span></Link>
   <button type="button" className={'service-pin-btn'+(isPinned?' is-pinned':'')} aria-pressed={isPinned} aria-label={isPinned?`เลิกปักหมุด ${s.title}`:`ปักหมุด ${s.title}`} title={isPinned?'เลิกปักหมุด':'ปักหมุดขึ้นด้านบน'} onClick={()=>togglePin(s.id)}><Pin size={15}/></button>
  </div>
 );
 return <div className="services-hub"><section className="services-intro"><div><span className="eyebrow">MADE FOR YOUR EVERYDAY</span><h2>ทุกเรื่องเงิน<br/>อยู่ใกล้กว่าที่คิด</h2><p>เลือกสิ่งที่อยากทำ แล้วไปต่อได้เลย</p></div><div className="hub-quick"><span className="hub-quick-icon"><Plus size={25}/></span><strong>วันนี้มีรายการใหม่ไหม?</strong><p>บันทึกเงินเข้า เงินออก หรือโอนระหว่างบัญชี</p><Button onClick={onAdd}>เพิ่มรายการเงิน <ArrowUpRight size={17}/></Button></div></section>
 <div className="hub-search"><Search size={19}/><input aria-label="ค้นหาบริการ" placeholder="ค้นหาบริการ เช่น บัญชี สลิป หรือ AI" value={query} maxLength={100} onChange={e=>setQuery(e.target.value)}/>{query&&<button className="icon-button" aria-label="ล้างคำค้นหาบริการ" onClick={()=>setQuery('')}><X size={17}/></button>}<span>{filtered.length} บริการ</span></div>
 {filtered.length?<>
  {pinnedRows.length>0&&<section className="service-group service-group-pinned"><div className="service-group-title"><h3><Pin size={17}/>ปักหมุดไว้</h3><span>{pinnedRows.length} บริการ</span></div><div className="service-grid">{pinnedRows.map(s=>renderCard(s,true))}</div></section>}
  {['ดูแลการเงิน','ผู้ช่วยของคุณ','จัดการพื้นที่ของคุณ'].map(group=>{const rows=unpinnedFiltered.filter(s=>s.group===group);return rows.length?<section key={group} className="service-group"><div className="service-group-title"><h3>{group}</h3><span>{rows.length} บริการ</span></div><div className="service-grid">{rows.map(s=>renderCard(s,false))}</div></section>:null;})}
 </>:<div className="panel report-empty"><h3>ไม่พบบริการที่ค้นหา</h3><p>ลองค้นหาชื่ออื่น เช่น บัญชี หรือ AI</p><button onClick={()=>setQuery('')}>ดูบริการทั้งหมด</button></div>}
 </div>;
}

export function AccountManager({accounts,categories=false,busy,onCreate}:{accounts:ManagedAccount[];categories?:boolean;busy:boolean;onCreate:(data:{name:string;kind:string})=>Promise<boolean>}){
 const [tab,setTab]=useState('expense');
 const wallets=accounts.filter(a=>['asset','liability'].includes(a.kind));
 const rows=accounts.filter(a=>a.kind===tab);
 return <div className="management-page">
 <div className="management-switch"><Link href="/accounts" aria-current={!categories?'page':undefined}><Wallet size={18}/>บัญชี</Link><Link href="/categories" aria-current={categories?'page':undefined}><Tags size={18}/>หมวดหมู่</Link></div>
 {categories?<section className="panel category-directory"><div className="category-tabs"><button onClick={()=>setTab('expense')} aria-pressed={tab==='expense'}>หมวดรายจ่าย <span>{accounts.filter(a=>a.kind==='expense').length}</span></button><button onClick={()=>setTab('income')} aria-pressed={tab==='income'}>หมวดรายรับ <span>{accounts.filter(a=>a.kind==='income').length}</span></button></div><p className="muted small">กดหมวดเพื่อดูรายการทั้งหมดที่ใช้หมวดนี้</p><div className="category-grid">{rows.map(a=><Link href={'/transactions?category_id='+encodeURIComponent(a.id)+'&kind='+tab} key={a.id} className="category-tile"><span className={'service-icon '+(tab==='expense'?'rose':'sage')}><Tags size={19}/></span><strong>{a.name}</strong><ArrowUpRight size={17}/></Link>)}</div>{!rows.length&&<p className="report-empty">ยังไม่มีหมวดประเภทนี้ เพิ่มหมวดแรกด้านล่างได้เลย</p>}</section>:<><div className="account-summary"><div><span>เงินในบัญชีและกระเป๋าเงิน</span><strong>{money(wallets.filter(a=>a.kind==='asset').reduce((sum,a)=>sum+a.balance,0))}</strong></div><div><span>ยอดบัตรเครดิตและหนี้สิน</span><strong>{money(wallets.filter(a=>a.kind==='liability').reduce((sum,a)=>sum+a.balance,0))}</strong></div></div><div className="account-grid">{wallets.map(a=><Link href={'/transactions?account_id='+encodeURIComponent(a.id)} className="panel account" key={a.id}><Wallet size={21}/><span className="muted small">{a.kind==='asset'?'บัญชีเงิน / กระเป๋าเงิน':'บัตรเครดิต / หนี้สิน'}</span><h3>{a.name}</h3><h2>{money(a.balance)}</h2><span className="account-view">ดูรายการ <ArrowUpRight size={14}/></span></Link>)}</div>{!wallets.length&&<p className="panel report-empty">ยังไม่มีบัญชี เพิ่มบัญชีแรกด้านล่างได้เลย</p>}</>}
 <section className="panel management-create" id="management-create"><h3><Plus size={19}/>{categories?'เพิ่มหมวดหมู่':'เพิ่มบัญชี'}</h3><p className="muted small">{categories?'หมวดหมู่ช่วยจัดกลุ่มว่าเงินมาจากไหน และใช้ไปกับอะไร':'บัญชีคือที่เก็บเงินหรือยอดหนี้ เช่น เงินสด ธนาคาร และบัตรเครดิต'}</p><form className="inline-form" onSubmit={async e=>{e.preventDefault();const form=e.currentTarget;const data=new FormData(form);if(await onCreate({name:String(data.get('name')),kind:String(data.get('kind'))})){if(categories)setTab(String(data.get('kind')));form.reset();}}}><label>{categories?'ชื่อหมวดหมู่':'ชื่อบัญชี'}<input name="name" placeholder={categories?'เช่น ค่าเดินทาง, เงินเดือน':'เช่น เงินสด, ธนาคาร, บัตรเครดิต'} required maxLength={100}/></label><label>ประเภท<select name="kind" key={categories?tab:'wallet'} defaultValue={categories?tab:'asset'}>{categories?<><option value="expense">หมวดรายจ่าย</option><option value="income">หมวดรายรับ</option></>:<><option value="asset">บัญชีเงิน / กระเป๋าเงิน</option><option value="liability">บัตรเครดิต / หนี้สิน</option></>}</select></label><Button disabled={busy} type="submit">{categories?'เพิ่มหมวดหมู่':'เพิ่มบัญชี'}</Button></form>{!categories&&<p className="muted small">กำหนดยอดตั้งต้นผ่าน “เพิ่มรายการ → ยอดตั้งต้น” หลังสร้างบัญชี</p>}</section>
 </div>;
}

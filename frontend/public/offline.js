import {hasVault,saveVaultWithKey,unlockVaultWithKey,clearVault,VAULT_KEY} from './offline-store.js';
let vault=null,vaultKey=null,vaultSalt=null,vaultIterations=600000,vaultEpoch=null,busy=false,connected=false,unlockEpoch=0;
let probeController,idleTimer;
const IDLE_LOCK_MS=10*60*1000;
const $=id=>document.getElementById(id),money=n=>new Intl.NumberFormat('th-TH',{style:'currency',currency:'THB'}).format(n/100);
function node(tag,text,cls){const el=document.createElement(tag);if(text!==undefined)el.textContent=text;if(cls)el.className=cls;return el;}
function message(error='',notice=''){$('error').textContent=error;$('notice').textContent=notice;}
function network(){$('network').textContent=connected?'ออนไลน์ · ส่งร่างได้เมื่อเข้าสู่ระบบ':'ออฟไลน์ · เตรียมร่างได้';for(const button of document.querySelectorAll('[data-online]'))button.disabled=busy||!connected;}
function resetIdle(){
 if(idleTimer)clearTimeout(idleTimer);
 if(!vault)return;
 idleTimer=setTimeout(()=>{lock();message('','ล็อกอัตโนมัติหลังไม่มีการใช้งาน');},IDLE_LOCK_MS);
}
async function probe(restart=false){
 if(document.hidden&&!restart)return;
 if(!navigator.onLine&&!restart){connected=false;network();return;}
 if(probeController&&!restart)return;
 probeController?.abort();
 const controller=new AbortController();
 probeController=controller;
 const timeout=setTimeout(()=>controller.abort(),2000);
 let reachable=false;
 try{
  const response=await fetch('/api/health',{cache:'no-store',signal:controller.signal});
  reachable=!controller.signal.aborted&&response.ok;
 }catch{
  // The probe can time out even when the phone still has internet access.
 }finally{
  clearTimeout(timeout);
  if(probeController===controller){probeController=undefined;connected=reachable;network();}
 }
}
function lock(){
 unlockEpoch++;
 if(idleTimer){clearTimeout(idleTimer);idleTimer=undefined;}
 vault=null;vaultKey=null;vaultSalt=null;vaultEpoch=null;
 $('workspace').replaceChildren();$('workspace').hidden=true;$('unlock').hidden=false;$('lock').hidden=true;$('unlock-form').reset();$('empty').hidden=hasVault();message();
}
async function request(path,method='GET',data){const r=await fetch('/api'+path,{method,cache:'no-store',headers:{'X-SF-Request':'1',...(data?{'Content-Type':'application/json'}:{})},body:data?JSON.stringify(data):undefined});const result=await r.json().catch(()=>({}));if(!r.ok)throw new Error(typeof result.detail==='string'?result.detail:r.status===401?'กรุณาเข้าสู่ระบบบนเว็บก่อนส่งร่าง':'ทำรายการไม่สำเร็จ');return result;}
async function authorize(){if(!connected)throw new Error('ต้องออนไลน์และเข้าสู่ระบบก่อนส่งร่าง');const user=await request('/auth/me');if(user.id!==vault.user_id)throw new Error('บัญชีที่เข้าสู่ระบบไม่ตรงกับเจ้าของข้อมูลออฟไลน์ กรุณาใช้บัญชีเดิม');const spaces=await request('/workspaces');if(!spaces.some(w=>w.id===vault.workspace_id))throw new Error('พื้นที่นี้ถูกเก็บเข้าคลังหรือคุณไม่มีสิทธิ์แล้ว');}
async function persist(){if(!vaultKey||!vaultSalt)throw new Error('กรุณาปลดล็อกใหม่อีกครั้ง');await saveVaultWithKey(vault,vaultKey,vaultSalt,vaultIterations,vaultEpoch);}
async function act(action){if(busy)return;resetIdle();busy=true;network();message();try{await action();}catch(e){message(e instanceof Error?e.message:'ทำรายการไม่สำเร็จ');}finally{busy=false;network();}}
function render(){
 const root=$('workspace');root.replaceChildren();root.hidden=false;$('unlock').hidden=true;$('lock').hidden=false;
 const overview=node('section',undefined,'panel');overview.append(node('h2',vault.workspace_name),node('p','เก็บเมื่อ '+new Date(vault.saved_at).toLocaleString('th-TH')+' · ภาพข้อมูลย้อนหลัง','muted'));
 const accounts=node('div',undefined,'account-grid');for(const a of vault.accounts.filter(a=>['asset','liability'].includes(a.kind))){const card=node('div',undefined,'account');card.append(node('span',a.name),node('strong',money(a.balance)));accounts.append(card);}overview.append(accounts);root.append(overview);
 const drafts=node('section',undefined,'panel');drafts.append(node('h2','ร่างรายการ'),node('p','พิมพ์เช่น “กาแฟ 75 จากเงินสด” เก็บไว้บนเครื่องก่อนส่งได้สูงสุด 20 ร่าง','muted'));
 const form=node('form'),label=node('label','ข้อความร่างรายการ'),input=node('textarea');input.name='text';input.required=true;input.maxLength=4000;input.rows=3;label.append(input);form.append(label,node('button','เก็บร่างบนเครื่อง'));
 form.addEventListener('submit',e=>{e.preventDefault();act(async()=>{const text=input.value.trim();if(!text)throw new Error('กรุณาพิมพ์ร่างรายการ');if(vault.drafts.length>=20)throw new Error('มีครบ 20 ร่างแล้ว กรุณาส่งหรือลบร่างก่อน');vault.drafts.push({id:crypto.randomUUID(),text});await persist();render();message('','เก็บร่างบนเครื่องแล้ว ยังไม่ได้ส่งหรือบันทึกยอด');});});drafts.append(form);
 for(const draft of vault.drafts){
  const card=node('article',undefined,'draft');card.append(node('p',draft.text));
  if(draft.review)card.append(node('pre',draft.review));
  else if(draft.pending_job)card.append(node('p','ส่งเข้าคิวให้ AI กำลังทวนแล้ว ยังไม่บันทึก เปิดแชทบนเว็บเพื่อตรวจและยืนยันค่ะ','muted'));
  const edit=node('details'),editForm=node('form'),editLabel=node('label','แก้ไขข้อความร่าง'),editInput=node('textarea');editInput.required=true;editInput.maxLength=4000;editInput.rows=3;editInput.value=draft.text;editLabel.append(editInput);editForm.append(editLabel,node('button','เก็บข้อความร่างที่แก้ไข'));editForm.addEventListener('submit',e=>{e.preventDefault();act(async()=>{const text=editInput.value.trim();if(!text)throw new Error('กรุณาพิมพ์ร่างรายการ');draft.text=text;delete draft.review;delete draft.pending_job;await persist();render();message('','แก้ร่างบนเครื่องแล้ว ยังไม่ได้ส่งให้ระบบ');});});edit.append(node('summary','แก้ไขร่าง'),editForm);card.append(edit);

  const send=node('button',draft.review||draft.pending_job?'ส่งให้ทวนใหม่':'ส่งร่างให้ทวน');send.type='button';send.dataset.online='1';send.addEventListener('click',()=>act(async()=>{
   await authorize();const base='/workspaces/'+vault.workspace_id;
   if(!draft.conversation_id){const c=await request(base+'/conversations','POST',{privacy:'private',title:'ร่างออฟไลน์'});draft.conversation_id=c.id;await persist();}
   const beforePage=await request(base+'/conversations/'+draft.conversation_id+'/messages/page');
   const prevAssistantId=beforePage.items.filter(m=>m.role==='assistant').at(-1)?.id||'';
   const submitted=await request(base+'/conversations/'+draft.conversation_id+'/messages','POST',{text:draft.text});
   if(submitted&&submitted.job_id){
    delete draft.review;
    draft.pending_job=submitted.job_id;
   }else{
    delete draft.pending_job;
    const page=await request(base+'/conversations/'+draft.conversation_id+'/messages/page');
    const reply=page.items.filter(m=>m.role==='assistant'&&m.id!==prevAssistantId).at(-1);
    draft.review=reply?.content||'ส่งแล้ว ยังไม่บันทึก เปิดแชทบนเว็บเพื่อตรวจข้อความตอบกลับ';
   }
   await persist();render();message('','ส่งให้ทวนแล้ว ยังไม่มีการลงยอดจนกว่าจะพิมพ์ยืนยัน');
  }));card.append(send);
  if(draft.conversation_id){const link=node('a',' เปิดแชทนี้บนเว็บ');link.href='/assistant?workspace='+encodeURIComponent(vault.workspace_id)+'&conversation='+encodeURIComponent(draft.conversation_id);link.addEventListener('click',()=>sessionStorage.setItem('sf-workspace',vault.workspace_id));card.append(link);}
  if(draft.review){const confirm=node('form',undefined,'confirm'),l=node('label','พิมพ์ยืนยันพร้อมรหัสจากข้อความทวน'),field=node('input');field.name='confirmation';field.required=true;field.maxLength=30;field.autocomplete='off';l.append(field);const button=node('button','ส่งข้อความยืนยัน');button.dataset.online='1';confirm.append(l,button);confirm.addEventListener('submit',e=>{e.preventDefault();act(async()=>{const text=field.value.trim();if(!/^ยืนยัน [0-9a-fA-F]{8}$/.test(text))throw new Error('พิมพ์ ยืนยัน ตามด้วยรหัส 8 ตัวจากข้อความทวน');await authorize();const base='/workspaces/'+vault.workspace_id+'/conversations/'+draft.conversation_id;await request(base+'/messages','POST',{text});const result=await request(base+'/messages/page'),reply=result.items.filter(m=>m.role==='assistant').at(-1)?.content||'';if(/^(?:บันทึกรายการเรียบร้อย|แก้ไขและเก็บประวัติเดิม|ข้อเสนอนี้บันทึกแล้ว)/.test(reply)){vault.drafts=vault.drafts.filter(d=>d.id!==draft.id);await persist();render();message('',reply);}else{draft.review=reply;await persist();render();message('ยังไม่บันทึก กรุณาตรวจข้อความทวนล่าสุด');}});});card.append(confirm);}
  const remove=node('button','ลบร่างบนเครื่อง','secondary');remove.type='button';remove.addEventListener('click',()=>act(async()=>{vault.drafts=vault.drafts.filter(d=>d.id!==draft.id);await persist();render();message('','ลบร่างบนเครื่องแล้ว ข้อเสนอที่เคยส่งยังต้องยกเลิกในแชทหรือรอหมดอายุ');}));card.append(remove);drafts.append(card);
 }root.append(drafts);
 const tx=node('section',undefined,'panel');tx.append(node('h2','รายการที่เก็บไว้ · '+vault.transactions.length+' รายการ'));for(const t of vault.transactions){const row=node('div',undefined,'transaction');row.append(node('strong',t.description),node('div',t.occurred_on+' · '+({'expense':'รายจ่าย','income':'รายรับ','transfer':'โอนเงิน','card_payment':'จ่ายบัตร','opening':'ยอดตั้งต้น'}[t.kind]||t.kind)+' · '+money(t.amount)));tx.append(row);}root.append(tx);network();
}
$('unlock-form').addEventListener('submit',e=>{e.preventDefault();act(async()=>{const value=new FormData(e.target).get('password'),epoch=unlockEpoch;const opened=await unlockVaultWithKey(value);if(document.hidden||epoch!==unlockEpoch)return;vault=opened.data;vaultKey=opened.cryptoKey;vaultSalt=opened.salt;vaultIterations=opened.iterations;vaultEpoch=opened.epoch;e.target.reset();resetIdle();render();});});
$('lock').addEventListener('click',lock);$('erase').addEventListener('click',()=>{clearVault();lock();message('','ล้างข้อมูลและร่างบนเครื่องนี้แล้ว');});
window.addEventListener('online',()=>probe(true));window.addEventListener('offline',()=>{probeController?.abort();connected=false;network();});$('retry-network').addEventListener('click',()=>probe(true));setInterval(()=>probe(false),15000);window.addEventListener('storage',e=>{if(e.key===null||e.key===VAULT_KEY)lock();});window.addEventListener('sf-vault-cleared',lock);document.addEventListener('visibilitychange',()=>{if(document.hidden)lock();else probe(true);});
for(const ev of ['pointerdown','keydown'])window.addEventListener(ev,resetIdle,{passive:true});
network();lock();probe();

// Explicit opt-in encrypted device vault. Never store session cookies or API keys.
export const VAULT_KEY='sf-offline-v1';
const DEFAULT_ITERATIONS=600000;
const MIN_ITERATIONS=210000;
const encode=bytes=>{let s='';for(const b of bytes)s+=String.fromCharCode(b);return btoa(s);};
const decode=s=>Uint8Array.from(atob(s),c=>c.charCodeAt(0));
async function deriveKey(password,salt,iterations){
 const material=await crypto.subtle.importKey('raw',new TextEncoder().encode(password),'PBKDF2',false,['deriveKey']);
 return crypto.subtle.deriveKey({name:'PBKDF2',salt,iterations,hash:'SHA-256'},material,{name:'AES-GCM',length:256},false,['encrypt','decrypt']);
}
export function hasVault(){return !!localStorage.getItem(VAULT_KEY);}
export async function saveVaultWithKey(data,cryptoKey,salt,iterations=DEFAULT_ITERATIONS,expectedEpoch){
 const epoch=expectedEpoch!==undefined?expectedEpoch:localStorage.getItem('sf-offline-epoch');
 const iv=crypto.getRandomValues(new Uint8Array(12));
 const ciphertext=await crypto.subtle.encrypt({name:'AES-GCM',iv},cryptoKey,new TextEncoder().encode(JSON.stringify(data)));
 if(localStorage.getItem('sf-offline-epoch')!==epoch)throw new Error('ข้อมูลออฟไลน์ถูกล้างแล้ว กรุณาลองใหม่');
 localStorage.setItem(VAULT_KEY,JSON.stringify({version:2,iterations,salt:encode(salt),iv:encode(iv),cipher:encode(new Uint8Array(ciphertext))}));
}
export async function saveVault(data,password){
 if(password.length<12||password.length>200)throw new Error('รหัสออฟไลน์ต้องมี 12–200 ตัวอักษร');
 const epoch=localStorage.getItem('sf-offline-epoch');
 const salt=crypto.getRandomValues(new Uint8Array(16));
 const derived=await deriveKey(password,salt,DEFAULT_ITERATIONS);
 await saveVaultWithKey(data,derived,salt,DEFAULT_ITERATIONS,epoch);
}
export async function unlockVaultWithKey(password){
 const raw=localStorage.getItem(VAULT_KEY);if(!raw)throw new Error('ยังไม่มีข้อมูลออฟไลน์ ไปที่ตั้งค่าเพื่อเลือกเก็บข้อมูลก่อน');
 try{
  const epoch=localStorage.getItem('sf-offline-epoch');
  const v=JSON.parse(raw);
  if(v.version!==1&&v.version!==2)throw new Error();
  const iterations=v.version===2&&Number.isInteger(v.iterations)&&v.iterations>=MIN_ITERATIONS?v.iterations:MIN_ITERATIONS;
  const salt=decode(v.salt);
  const cryptoKey=await deriveKey(password,salt,iterations);
  const bytes=await crypto.subtle.decrypt({name:'AES-GCM',iv:decode(v.iv)},cryptoKey,decode(v.cipher));
  const data=JSON.parse(new TextDecoder().decode(bytes));
  if(data.version!==1||!Array.isArray(data.drafts)||!data.user_id||!data.workspace_id)throw new Error();
  if(localStorage.getItem('sf-offline-epoch')!==epoch)throw new Error();
  return {data,cryptoKey,salt,iterations,epoch};
 }catch{throw new Error('รหัสออฟไลน์ไม่ถูกต้อง หรือข้อมูลบนเครื่องเสียหาย');}
}
export async function unlockVault(password){
 return (await unlockVaultWithKey(password)).data;
}
export function clearVault(){localStorage.setItem('sf-offline-epoch',Date.now()+'-'+Math.random().toString(36).slice(2));localStorage.removeItem(VAULT_KEY);window.dispatchEvent(new Event('sf-vault-cleared'));}

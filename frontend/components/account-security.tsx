"use client";

import {useEffect, useState} from 'react';
import {Check, Copy, ShieldCheck, Send} from 'lucide-react';
import {Button} from './ui/button';
import {apiRequest} from '../lib/api';

type Factor = {enabled: boolean; recovery_codes_remaining: number};
type LoginSession = {id: string; current: boolean; expires: number; created_at: number | null; user_agent: string | null};
type Sessions = {items: LoginSession[]; has_more: boolean};
type TelegramLinkItem = {workspace_id: string; workspace_name: string; telegram_masked: string};
const time = (seconds: number) => new Date(seconds * 1000).toLocaleString('th-TH', {dateStyle: 'medium', timeStyle: 'short'});

function deviceName(agent: string | null) {
 if (!agent) return 'อุปกรณ์ที่ไม่ทราบชื่อ';
 const browser = /Edg/i.test(agent) ? 'Edge' : /Firefox|FxiOS/i.test(agent) ? 'Firefox'
  : /Chrome|CriOS/i.test(agent) ? 'Chrome' : /Safari/i.test(agent) ? 'Safari' : '';
 // Check Android/iPhone/iPad BEFORE Linux (Android User-Agents contain "Linux; Android ...").
 const platform = /Android/i.test(agent) ? 'Android'
  : /iPhone/i.test(agent) ? 'iPhone'
  : /iPad/i.test(agent) ? 'iPad'
  : /Windows/i.test(agent) ? 'Windows'
  : /Macintosh/i.test(agent) ? 'Macintosh'
  : /Linux/i.test(agent) ? 'Linux' : '';
 return [browser, platform].filter(Boolean).join(' · ') || 'อุปกรณ์ที่ไม่ทราบชื่อ';
}

export function SecondFactorInput({authenticatorOnly = false}: {authenticatorOnly?: boolean}) {
 return <label>{authenticatorOnly ? 'รหัส 6 หลักจากแอปยืนยันตัวตน' : 'รหัสยืนยันสองขั้นตอนหรือรหัสสำรอง'}
  <input name="code" type="text" autoComplete="one-time-code" autoCapitalize="off" spellCheck={false}
   inputMode={authenticatorOnly ? 'numeric' : undefined} maxLength={authenticatorOnly ? 6 : 40} required/>
 </label>;
}

export function AccountSecurity({refreshKey}: {refreshKey: number}) {
 const [factor, setFactor] = useState<Factor | null>(null);
 const [sessions, setSessions] = useState<Sessions | null>(null);
 const [telegramLinks, setTelegramLinks] = useState<TelegramLinkItem[]>([]);
 const [page, setPage] = useState(1);
 const [revision, setRevision] = useState(0);
 const [secret, setSecret] = useState('');
 const [recovery, setRecovery] = useState<string[]>([]);
 const [copiedKind, setCopiedKind] = useState<'secret' | 'recovery' | ''>('');
 const [changing, setChanging] = useState(false);
 const [busy, setBusy] = useState(false);
 const [error, setError] = useState('');
 const [sessionsError, setSessionsError] = useState('');
 const [notice, setNotice] = useState('');

 useEffect(() => {
  const controller = new AbortController();
  setError('');
  Promise.all([
   apiRequest<Factor>('/auth/two-factor', {signal: controller.signal}),
   apiRequest<{items: TelegramLinkItem[]}>('/auth/telegram-links', {signal: controller.signal}),
  ]).then(([status, links]) => {
   if (controller.signal.aborted) return;
   setFactor(status);
   setTelegramLinks(links.items || []);
  }).catch(err => {if (!controller.signal.aborted) setError((err as Error).message);});
  return () => controller.abort();
 }, [revision, refreshKey]);

 useEffect(() => {
  const controller = new AbortController();
  setSessionsError('');
  apiRequest<Sessions>(`/auth/sessions?page=${page}`, {signal: controller.signal})
   .then(devices => { if (!controller.signal.aborted) setSessions(devices); })
   .catch(err => { if (!controller.signal.aborted) setSessionsError((err as Error).message); });
  return () => controller.abort();
 }, [page, revision, refreshKey]);

 async function perform(action: () => Promise<void>) {
  setError('');
  setNotice('');
  setBusy(true);
  try { await action(); }
  catch (err) { setError((err as Error).message); }
  finally { setBusy(false); }
 }

 async function copyText(text: string, kind: 'secret' | 'recovery') {
  try {
   await navigator.clipboard.writeText(text);
   setCopiedKind(kind);
   setTimeout(() => setCopiedKind(old => old === kind ? '' : old), 2000);
  } catch {
   setError('คัดลอกอัตโนมัติไม่ได้ กรุณาเลือกข้อความแล้วคัดลอกเอง');
  }
 }

 async function updateFactor(form: HTMLFormElement) {
  const data = Object.fromEntries(new FormData(form));
  const mode = factor?.enabled ? 'disable' : secret ? 'enable' : 'setup';
  await perform(async () => {
   if (mode === 'setup') {
    const next = await apiRequest<{secret: string}>('/auth/two-factor/setup', {method: 'POST', body: data});
    form.reset();
    setSecret(next.secret);
    return;
   }
   const next = await apiRequest<{recovery_codes?: string[]}>(`/auth/two-factor/${mode}`, {method: 'POST', body: data});
   form.reset();
   setRecovery(next.recovery_codes || []);
   setChanging(false);
   setSecret('');
   setNotice(mode === 'enable' ? 'เปิดการยืนยันสองขั้นตอนแล้ว' : 'ปิดการยืนยันสองขั้นตอนแล้ว');
   setPage(1);
   setRevision(value => value + 1);
  });
 }

 function revoke(session: LoginSession) {
  void perform(async () => {
   await apiRequest(`/auth/sessions/${session.id}`, {method: 'DELETE'});
   setNotice('ออกจากระบบอุปกรณ์ที่เลือกแล้ว');
   if (sessions?.items.length === 1 && page > 1) setPage(page - 1);
   setRevision(value => value + 1);
  });
 }

 function unlinkTelegram(link: TelegramLinkItem) {
  void perform(async () => {
   await apiRequest(`/auth/telegram-links/${link.workspace_id}`, {method: 'DELETE'});
   setNotice(`ยกเลิกการเชื่อม Telegram ของพื้นที่ “${link.workspace_name}” แล้ว`);
   setRevision(value => value + 1);
  });
 }

 return <section className="panel account-settings" aria-labelledby="account-security-title">
  <h3 id="account-security-title"><ShieldCheck size={20}/>ความปลอดภัยของบัญชี</h3>
  {factor && <>
   <p>{factor.enabled ? `เปิดการยืนยันสองขั้นตอน · รหัสสำรองเหลือ ${factor.recovery_codes_remaining} รหัส` : 'ตั้งค่าการยืนยันสองขั้นตอนด้วยแอปยืนยันตัวตน'}</p>
   {changing ? <form key={secret ? 'verify' : 'password'} onSubmit={event => {event.preventDefault(); void updateFactor(event.currentTarget);}}>
    {!secret && <label>รหัสผ่านปัจจุบันสำหรับความปลอดภัย<input name="password" type="password" autoComplete="current-password" maxLength={200} required disabled={busy}/></label>}
    {secret && <div className="muted"><p>เพิ่มคีย์นี้ในแอปยืนยันตัวตน เลือกชนิดตามเวลา แล้วกรอกรหัสใน 10 นาที</p><div className="flex flex-wrap items-center gap-2 mt-1"><code className="link-code" aria-label="คีย์ตั้งค่าแอปยืนยันตัวตน">{secret}</code><Button type="button" size="sm" variant="outline" onClick={() => void copyText(secret, 'secret')}>{copiedKind === 'secret' ? <><Check size={14}/> คัดลอกแล้ว</> : <><Copy size={14}/> คัดลอกคีย์</>}</Button></div></div>}
    {(factor.enabled || secret) && <SecondFactorInput authenticatorOnly={!!secret}/>}
    <p className="muted small">เมื่อเปลี่ยนการยืนยันสองขั้นตอน อุปกรณ์อื่นจะถูกออกจากระบบ</p>
    <div className="flex flex-wrap gap-2">
     <Button disabled={busy}>{factor.enabled ? 'ยืนยันปิดสองขั้นตอน' : secret ? 'ยืนยันเปิดสองขั้นตอน' : 'สร้างคีย์ตั้งค่า'}</Button>
     <Button type="button" variant="outline" disabled={busy} onClick={() => {setSecret(''); setChanging(false); setError('');}}>ยกเลิก</Button>
    </div>
   </form> : <Button type="button" variant="outline" disabled={busy} onClick={() => {setChanging(true); setError(''); setNotice('');}}>{factor.enabled ? 'ปิดการยืนยันสองขั้นตอน' : 'เปิดการยืนยันสองขั้นตอน'}</Button>}
   {!!recovery.length && <div className="notice">
    <strong>เก็บรหัสสำรองไว้ในที่ปลอดภัย</strong>
    <p>รหัสแต่ละชุดใช้ได้ครั้งเดียว และจะแสดงในหน้านี้ครั้งเดียว</p>
    <ul aria-label="รหัสสำรอง">{recovery.map(code => <li key={code}><code>{code}</code></li>)}</ul>
    <div className="flex flex-wrap gap-2">
     <Button type="button" variant="outline" onClick={() => void copyText(recovery.join('\n'), 'recovery')}>{copiedKind === 'recovery' ? <><Check size={14}/> คัดลอกทั้งหมดแล้ว</> : <><Copy size={14}/> คัดลอกรหัสทั้งหมด</>}</Button>
     <Button type="button" variant="outline" onClick={() => setRecovery([])}>เก็บรหัสแล้ว</Button>
    </div>
   </div>}
  </>}
  <hr/>
  <h3>อุปกรณ์ที่เข้าสู่ระบบ</h3>
  {sessionsError && <p className="error" role="alert">{sessionsError}</p>}
  {sessions && <>
   <div className="invite-list">{sessions.items.map(session => <article key={session.id}>
    <div><strong>{deviceName(session.user_agent)}{session.current ? ' · อุปกรณ์นี้' : ''}</strong>
     {session.created_at && <span>เข้าสู่ระบบ {time(session.created_at)}</span>}
     <span>หมดอายุ {time(session.expires)}</span>
    </div>
    {!session.current && <Button size="sm" variant="outline" disabled={busy} onClick={() => revoke(session)}>ออกจากระบบอุปกรณ์นี้</Button>}
   </article>)}</div>
   {(page > 1 || sessions.has_more) && <div className="flex flex-wrap gap-2">
    <Button size="sm" variant="outline" disabled={busy || page === 1} onClick={() => setPage(page - 1)}>หน้าก่อน</Button>
    <Button size="sm" variant="outline" disabled={busy || !sessions.has_more} onClick={() => setPage(page + 1)}>หน้าถัดไป</Button>
   </div>}
  </>}
  <hr/>
  <h3><Send size={18}/>การเชื่อมต่อ Telegram</h3>
  {telegramLinks.length ? <div className="invite-list">{telegramLinks.map(link => <article key={link.workspace_id}>
   <div><strong>Telegram · {link.workspace_name}</strong><span>บัญชี {link.telegram_masked}</span></div>
   <Button size="sm" variant="outline" disabled={busy} onClick={() => unlinkTelegram(link)}>ยกเลิกการเชื่อมต่อ</Button>
  </article>)}</div> : <p className="muted small">ยังไม่ได้เชื่อมต่อบอต Telegram กับบัญชีนี้</p>}
  {notice && <p className="notice" role="status">{notice}</p>}
  {error && <p className="error" role="alert">{error}</p>}
 </section>;
}

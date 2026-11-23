"use client";

import {useEffect, useState} from 'react';
import {ShieldCheck} from 'lucide-react';
import {Button} from './ui/button';
import {memberRequest as request} from './members';

type Factor = {enabled: boolean; recovery_codes_remaining: number};
type LoginSession = {id: string; current: boolean; expires: number; created_at: number | null; user_agent: string | null};
type Sessions = {items: LoginSession[]; has_more: boolean};
const time = (seconds: number) => new Date(seconds * 1000).toLocaleString('th-TH', {dateStyle: 'medium', timeStyle: 'short'});

function deviceName(agent: string | null) {
 if (!agent) return 'อุปกรณ์ที่ไม่ทราบชื่อ';
 const browser = /Edg/i.test(agent) ? 'Edge' : /Firefox|FxiOS/i.test(agent) ? 'Firefox'
  : /Chrome|CriOS/i.test(agent) ? 'Chrome' : /Safari/i.test(agent) ? 'Safari' : '';
 const platform = /Android|iPhone|iPad|Windows|Macintosh|Linux/.exec(agent)?.[0];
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
 const [page, setPage] = useState(1);
 const [revision, setRevision] = useState(0);
 const [secret, setSecret] = useState('');
 const [recovery, setRecovery] = useState<string[]>([]);
 const [changing, setChanging] = useState(false);
 const [busy, setBusy] = useState(false);
 const [error, setError] = useState('');
 const [notice, setNotice] = useState('');

 useEffect(() => {
  const controller = new AbortController();
  Promise.all([
   request<Factor>('/auth/two-factor', 'GET', undefined, controller.signal),
   request<Sessions>(`/auth/sessions?page=${page}`, 'GET', undefined, controller.signal),
  ]).then(([status, devices]) => {
   if (controller.signal.aborted) return;
   setFactor(status);
   setSessions(devices);
  }).catch(error => {if (!controller.signal.aborted) setError(error.message);});
  return () => controller.abort();
 }, [page, revision, refreshKey]);

 async function perform(action: () => Promise<void>) {
  setError('');
  setNotice('');
  setBusy(true);
  try { await action(); }
  catch (error) { setError((error as Error).message); }
  finally { setBusy(false); }
 }

 async function updateFactor(form: HTMLFormElement) {
  const data = Object.fromEntries(new FormData(form));
  const mode = factor?.enabled ? 'disable' : secret ? 'enable' : 'setup';
  form.reset();
  await perform(async () => {
   if (mode === 'setup') {
    const next = await request<{secret: string}>('/auth/two-factor/setup', 'POST', data);
    setSecret(next.secret);
    return;
   }
   const next = await request<{recovery_codes?: string[]}>(`/auth/two-factor/${mode}`, 'POST', data);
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
   await request(`/auth/sessions/${session.id}`, 'DELETE');
   setNotice('ออกจากระบบอุปกรณ์ที่เลือกแล้ว');
   if (sessions?.items.length === 1 && page > 1) setPage(page - 1);
   setRevision(value => value + 1);
  });
 }

 return <section className="panel account-settings" aria-labelledby="account-security-title">
  <h3 id="account-security-title"><ShieldCheck size={20}/>ความปลอดภัยของบัญชี</h3>
  {factor && <>
   <p>{factor.enabled ? `เปิดการยืนยันสองขั้นตอน · รหัสสำรองเหลือ ${factor.recovery_codes_remaining} รหัส` : 'ตั้งค่าการยืนยันสองขั้นตอนด้วยแอปยืนยันตัวตน'}</p>
   {changing ? <form key={secret ? 'verify' : 'password'} onSubmit={event => {event.preventDefault(); void updateFactor(event.currentTarget);}}>
    {!secret && <label>รหัสผ่านปัจจุบันสำหรับความปลอดภัย<input name="password" type="password" autoComplete="current-password" maxLength={200} required disabled={busy}/></label>}
    {secret && <p className="muted">เพิ่มคีย์นี้ในแอปยืนยันตัวตน เลือกชนิดตามเวลา แล้วกรอกรหัสใน 10 นาที<br/><code className="link-code" aria-label="คีย์ตั้งค่าแอปยืนยันตัวตน">{secret}</code></p>}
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
    <Button type="button" variant="outline" onClick={() => setRecovery([])}>เก็บรหัสแล้ว</Button>
   </div>}
  </>}
  <hr/>
  <h3>อุปกรณ์ที่เข้าสู่ระบบ</h3>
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
  {notice && <p className="notice" role="status">{notice}</p>}
  {error && <p className="error" role="alert">{error}</p>}
 </section>;
}

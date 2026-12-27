"use client";

import {useEffect, useState} from 'react';
import {apiRequest} from '../lib/api';

export function CloudAiNotice({base, inbox = false}: {base: string; inbox?: boolean}) {
 const [status, setStatus] = useState<boolean | null>(null);

 useEffect(() => {
  let request: AbortController | undefined;
  let initial = true;
  async function load() {
   request?.abort();
   const next = new AbortController();
   request = next;
   if (initial) {
    setStatus(null);
    initial = false;
   }
   try {
    const {cloud_enabled} = await apiRequest<{cloud_enabled: boolean}>(`${base}/ai/processing-policy`, {signal: next.signal});
    if (!next.signal.aborted) setStatus(cloud_enabled === true);
   } catch {
    // Keep last known or unknown status on transient error.
   }
  }
  void load();
  window.addEventListener('focus', load);
  return () => {
   request?.abort();
   window.removeEventListener('focus', load);
  };
 }, [base]);

 return <span className={status ? 'cloud-ai-notice cloud-ai-enabled' : 'cloud-ai-notice'}>{status === null ? 'ยังตรวจสถานะ Cloud AI ไม่ได้' : status
  ? `เปิด Cloud AI · ${inbox ? 'รูปสลิปและคำอธิบาย' : 'ข้อความ รูป และข้อมูลที่ใช้ตอบ'}อาจส่งไปยังผู้ให้บริการ`
  : 'ปิด Cloud AI · ใช้ Ollama ตามที่พื้นที่ตั้งค่าไว้ได้'}</span>;
}

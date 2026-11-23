"use client";

import {useEffect, useState} from 'react';

export function CloudAiNotice({base, inbox = false}: {base: string; inbox?: boolean}) {
 const [status, setStatus] = useState<boolean | null>(null);

 useEffect(() => {
  let request: AbortController | undefined;
  async function load() {
   request?.abort();
   const next = new AbortController();
   request = next;
   setStatus(null);
   try {
    const response = await fetch(`/api${base}/ai/processing-policy`, {signal: next.signal});
    if (response.ok) {
     const {cloud_enabled} = await response.json();
     if (!next.signal.aborted) setStatus(cloud_enabled === true);
    }
   } catch {
    // Keep the unknown status if the policy could not be loaded.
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

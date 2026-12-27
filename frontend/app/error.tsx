"use client";

import { useEffect } from "react";
import { Button } from "@/components/ui/button";

export default function AppError({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  useEffect(() => {
    console.error("Smart Finance UI error", error?.digest || error?.name);
  }, [error]);

  return (
    <main className="auth">
      <div className="auth-card" role="alert">
        <h1>เกิดข้อผิดพลาดในการแสดงผล</h1>
        <p className="muted">
          ข้อมูลบัญชีของคุณปลอดภัยบนเซิร์ฟเวอร์ ลองโหลดหน้านี้ใหม่อีกครั้งนะคะ
        </p>
        <div className="flex gap-2 flex-wrap">
          <Button type="button" onClick={reset}>
            ลองใหม่
          </Button>
          <Button
            type="button"
            variant="outline"
            onClick={() => window.location.assign("/")}
          >
            กลับหน้าหลัก
          </Button>
        </div>
      </div>
    </main>
  );
}

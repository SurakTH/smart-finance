import Link from "next/link";

export default function NotFound() {
  return (
    <div className="login-page">
      <div className="login-card">
        <p className="eyebrow">404 · ไม่พบหน้านี้</p>
        <h1>ไม่พบหน้าที่คุณกำลังเปิด</h1>
        <p className="muted">
          ลิงก์นี้อาจไม่ถูกต้องหรือถูกย้ายแล้ว ข้อมูลการเงินของคุณยังปลอดภัยอยู่ตามปกติ
        </p>
        <div className="flex gap-2 flex-wrap" style={{ marginTop: 20 }}>
          <Link href="/" className="button-primary" style={{ display: "inline-flex", alignItems: "center", justifyContent: "center", height: 48, padding: "0 20px", borderRadius: 12, fontWeight: 500 }}>
            กลับหน้าภาพรวม
          </Link>
          <Link href="/assistant" className="button-outline" style={{ display: "inline-flex", alignItems: "center", justifyContent: "center", height: 48, padding: "0 20px", borderRadius: 12, fontWeight: 500 }}>
            ไปที่แชท AI
          </Link>
        </div>
      </div>
    </div>
  );
}

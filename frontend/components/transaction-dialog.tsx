"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { X } from "lucide-react";
import { Button } from "./ui/button";
import { ReceiptDetails, type ReceiptInfo } from "./receipt-details";
import { parseBahtToSatang, todayBangkok } from "../lib/format";

export type DialogAccount = { id: string; name: string; kind: string; balance: number };
export type DialogProposal = {
  receipt?: ReceiptInfo | null;
  id: string;
  kind: string;
  description: string;
  amount: number | null;
  status: string;
  source: string;
  attachment_id?: string | null;
  occurred_on?: string | null;
  account_id?: string | null;
  category_id?: string | null;
};

const kinds: Record<string, string> = {
  income: "รายรับ",
  expense: "รายจ่าย",
  transfer: "โอนเงิน",
  opening: "ยอดตั้งต้น",
  card_payment: "จ่ายบัตรเครดิต",
  asset: "บัญชีเงิน",
  liability: "บัตรเครดิต / หนี้สิน",
  equity: "ทุนตั้งต้น",
};

export function TransactionDialog({
  proposal,
  accounts,
  wid,
  busy,
  close,
  submit,
}: {
  proposal: DialogProposal | "new";
  accounts: DialogAccount[];
  wid: string;
  busy: boolean;
  close: () => void;
  submit: (body: unknown) => Promise<void>;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const key = useRef(crypto.randomUUID());
  const opener = useRef<HTMLElement | null>(null);
  const [kind, setKind] = useState(proposal === "new" ? "expense" : proposal.kind);
  const [dialogError, setDialogError] = useState("");

  useEffect(() => {
    opener.current = document.activeElement as HTMLElement | null;
    const el = dialog.current;
    if (el && !el.open) {
      el.showModal();
    }
    return () => {
      if (el?.open) el.close();
      opener.current?.focus?.();
    };
  }, []);

  const wallets = accounts.filter(
    (a) =>
      a.kind === "asset" ||
      (a.kind === "liability" && ["expense", "opening"].includes(kind)),
  );

  async function onSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setDialogError("");
    const f = new FormData(e.currentTarget);
    const parsedAmount = parseBahtToSatang(String(f.get("amount") || ""));
    if (parsedAmount === null) {
      const input = e.currentTarget.elements.namedItem("amount") as HTMLInputElement | null;
      input?.setCustomValidity("จำนวนเงินต้องมากกว่า 0 และมีทศนิยมไม่เกิน 2 ตำแหน่ง");
      input?.reportValidity();
      return;
    }
    const description = String(f.get("description") || "").trim();
    if (!description) {
      setDialogError("กรุณาระบุรายละเอียดรายการ");
      return;
    }
    try {
      await submit({
        kind,
        account_id: f.get("account_id"),
        other_account_id: f.get("other_account_id") || null,
        category_id: f.get("category_id") || null,
        amount: parsedAmount,
        description,
        occurred_on: f.get("occurred_on"),
        idempotency_key: key.current,
      });
    } catch (err) {
      setDialogError(err instanceof Error ? err.message : "บันทึกรายการไม่สำเร็จ");
    }
  }

  return (
    <dialog
      ref={dialog}
      className="entry-dialog"
      onCancel={(e) => {
        if (busy) {
          e.preventDefault();
          return;
        }
        close();
      }}
      aria-labelledby="entry-title"
    >
      <div className="panel-heading">
        <h2 id="entry-title">
          {proposal === "new" ? "เพิ่มรายการเงิน" : "ตรวจสอบก่อนยืนยัน"}
        </h2>
        <button type="button" aria-label="ปิด" disabled={busy} onClick={close}>
          <X size={22} />
        </button>
      </div>
      {proposal !== "new" && (
        <p className="notice small">
          {proposal.source === "recurring"
            ? "รายการจากตารางประจำ กรุณาตรวจสอบยอดจริง วันที่ บัญชี และหมวดหมู่ก่อนยืนยัน"
            : "ข้อมูล AI อาจผิดพลาด ตรวจสอบจำนวนเงิน บัญชี และหมวดหมู่ก่อนบันทึก"}
        </p>
      )}
      {dialogError && (
        <p className="error" role="alert">
          {dialogError}
        </p>
      )}
      <form onSubmit={onSubmit}>
        {proposal !== "new" && proposal.attachment_id && (
          <img
            className="receipt-preview"
            alt="ภาพสลิปสำหรับตรวจสอบ"
            decoding="async"
            src={"/api/workspaces/" + wid + "/attachments/" + proposal.attachment_id}
          />
        )}
        <label>
          ประเภทรายการ
          <select value={kind} disabled={busy} onChange={(e) => setKind(e.target.value)}>
            {(proposal === "new"
              ? ["expense", "income", "transfer", "card_payment", "opening"]
              : ["expense", "income"]
            ).map((k) => (
              <option key={k} value={k}>
                {kinds[k]}
              </option>
            ))}
          </select>
        </label>
        {proposal !== "new" && <ReceiptDetails receipt={proposal.receipt} />}
        <div className="form-grid">
          <label>
            จำนวนเงิน (บาท)
            <input
              name="amount"
              inputMode="decimal"
              disabled={busy}
              defaultValue={
                proposal !== "new" && proposal.amount
                  ? (proposal.amount / 100).toFixed(2)
                  : ""
              }
              onInput={(e) => e.currentTarget.setCustomValidity("")}
              placeholder="0.00"
              required
            />
          </label>
          <label>
            วันที่
            <input
              name="occurred_on"
              type="date"
              disabled={busy}
              defaultValue={
                proposal !== "new" && proposal.occurred_on
                  ? proposal.occurred_on
                  : proposal !== "new" && proposal.receipt?.warnings?.includes("date_unreadable")
                    ? ""
                    : todayBangkok()
              }
              required
            />
          </label>
        </div>
        <label>
          รายละเอียด
          <input
            name="description"
            required
            disabled={busy}
            maxLength={300}
            defaultValue={proposal === "new" ? "" : proposal.description}
          />
        </label>
        <label>
          {kind === "income"
            ? "บัญชีรับเงิน"
            : kind === "opening"
              ? "บัญชีที่ตั้งยอด"
              : "บัญชีจ่ายเงิน"}
          <select
            name="account_id"
            required
            disabled={busy}
            key={"account-" + kind}
            defaultValue={proposal !== "new" && proposal.kind === kind ? proposal.account_id || "" : ""}
          >
            <option value="">เลือกบัญชี</option>
            {wallets.map((a) => (
              <option key={a.id} value={a.id}>
                {a.name} · {kinds[a.kind]}
              </option>
            ))}
          </select>
        </label>
        {["expense", "income"].includes(kind) && (
          <label>
            หมวดหมู่
            <select
              name="category_id"
              required
              disabled={busy}
              key={kind}
              defaultValue={proposal !== "new" && proposal.kind === kind ? proposal.category_id || "" : ""}
            >
              <option value="">เลือกหมวดหมู่</option>
              {accounts
                .filter((a) => a.kind === kind)
                .map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.name}
                  </option>
                ))}
            </select>
          </label>
        )}
        {["transfer", "card_payment"].includes(kind) && (
          <label>
            บัญชีปลายทาง
            <select name="other_account_id" required disabled={busy} key={kind}>
              <option value="">เลือกบัญชี</option>
              {accounts
                .filter((a) => a.kind === (kind === "transfer" ? "asset" : "liability"))
                .map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.name}
                  </option>
                ))}
            </select>
          </label>
        )}
        {kind === "opening" && (
          <p className="small muted">
            ใช้ได้ครั้งเดียวก่อนมีรายการอื่น ยอดบัตรเครดิตคือหนี้ที่ค้างชำระ
          </p>
        )}
        <div className="dialog-actions">
          <Button type="button" variant="outline" disabled={busy} onClick={close}>
            ยกเลิก
          </Button>
          <Button disabled={busy} aria-busy={busy}>
            {busy
              ? "กำลังบันทึก…"
              : proposal === "new"
                ? "บันทึกรายการ"
                : "ยืนยันและบันทึก"}
          </Button>
        </div>
      </form>
    </dialog>
  );
}

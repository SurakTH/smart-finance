"use client";

import {useState} from 'react';
import Link from 'next/link';
import {Button} from './ui/button';
import {memberRequest as request} from './members';

type Account = {id: string; name: string; kind: string};
type BalanceRow = {line: number; occurred_on?: string; balance?: number | null; balance_error?: string};
type LedgerTotals = {opening: number; incoming: number; outgoing: number; closing: number};
type Comparison = {totals: LedgerTotals; statement: number; transactions: string; ledgerRevision: number};

const currency = new Intl.NumberFormat('th-TH', {style: 'currency', currency: 'THB'});
const money = (satang: number) => currency.format(satang / 100);

function toSatang(input: string) {
 const parts = /^([+-]?)(\d+)(?:\.(\d{1,2}))?$/.exec(input.trim());
 if (!parts) return null;
 const [, sign, baht, fraction = ''] = parts;
 const total = Number(baht) * 100 + Number(fraction.padEnd(2, '0'));
 if (!Number.isSafeInteger(total) || total > 100_000_000_000) return null;
 return sign === '-' ? -total : total;
}

export function StatementReconciliation({wid, accounts, preview, ledgerRevision}: {
 wid: string;
 accounts: Account[];
 preview: {account_id: string; rows: BalanceRow[]} | null;
 ledgerRevision: number;
}) {
 const [account, setAccount] = useState('');
 const [start, setStart] = useState('');
 const [end, setEnd] = useState('');
 const [closing, setClosing] = useState('');
 const [busy, setBusy] = useState(false);
 const [error, setError] = useState('');
 const [result, setResult] = useState<Comparison | null>(null);

 function useCsvBalance(line: string) {
  const row = preview?.rows.find(item => String(item.line) === line);
  if (!preview || row?.balance == null || !row.occurred_on) return;
  const dates = preview.rows.flatMap(item => item.occurred_on ? [item.occurred_on] : []).sort();
  setAccount(preview.account_id);
  setStart(dates[0]);
  setEnd(row.occurred_on);
  setClosing((row.balance / 100).toFixed(2));
 }

 async function compare() {
  const statement = toSatang(closing);
  if (statement === null) {
   setError('กรอกยอดเป็นบาท ทศนิยมไม่เกิน 2 ตำแหน่ง เช่น 10920.00');
   return;
  }
  setBusy(true);
  setError('');
  const params = new URLSearchParams({account_id: account, start, end});
  try {
   const totals = await request<LedgerTotals>(`/workspaces/${wid}/imports/reconciliation?${params}`);
   params.set('workspace', wid);
   params.set('export', '1');
   setResult({totals, statement, transactions: `/transactions?${params}`, ledgerRevision});
  } catch (e) {
   setError((e as Error).message);
  } finally {
   setBusy(false);
  }
 }

 return <section className="panel" aria-labelledby="statement-reconciliation-title">
  <h3 id="statement-reconciliation-title">กระทบยอดกับ statement</h3>
  <p className="muted">เลือกบัญชีและช่วงวันที่ตาม statement ระบบใช้รายการที่บันทึกแล้วและนับถึงสิ้นวันปิดงวด</p>
  <form onSubmit={event => {event.preventDefault(); void compare();}} onChange={() => {setResult(null); setError('');}}>
   <fieldset disabled={busy}>
    {!!preview?.rows.some(row => row.balance != null) && <label>ใช้ยอดปิดจาก CSV
     <select value="" onChange={event => useCsvBalance(event.target.value)}>
      <option value="">เลือกแถวที่มียอดปิดงวด</option>
      {preview.rows.map(row => row.balance == null ? null :
       <option key={row.line} value={row.line}>แถว {row.line} · {row.occurred_on} · {money(row.balance)}</option>)}
     </select>
    </label>}
    {preview?.rows.some(row => row.balance_error) && <p className="muted small">บางแถวอ่านยอดคงเหลือไม่ได้ คุณกรอกยอดปิดงวดเองได้</p>}
    <div className="form-grid">
     <label>บัญชีสำหรับกระทบยอด<select required value={account} onChange={event => setAccount(event.target.value)}>
      <option value="">เลือกบัญชี</option>
      {accounts.filter(item => item.kind === 'asset').map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
     </select></label>
     <label>ยอดปิดจาก statement (บาท)<input required type="text" inputMode="decimal" value={closing} onChange={event => setClosing(event.target.value)}/></label>
     <label>วันเริ่มงวด<input required type="date" max={end || undefined} value={start} onChange={event => setStart(event.target.value)}/></label>
     <label>วันปิดงวด<input required type="date" min={start || undefined} value={end} onChange={event => setEnd(event.target.value)}/></label>
    </div>
    <Button type="submit" disabled={!account || !start || !end || !closing.trim()}>{busy ? 'กำลังเทียบยอด…' : 'เทียบยอดปิดงวด'}</Button>
   </fieldset>
  </form>
  {error && <p className="error" role="alert">{error}</p>}
  {result?.ledgerRevision === ledgerRevision && <div className="import-confirm" role="status">
   <h4>{result.totals.closing === result.statement ? 'ยอดปิดตรงกับ statement' : 'ยอดปิดต่างจาก statement'}</h4>
   <p>ยอดก่อนเริ่มงวด <strong>{money(result.totals.opening)}</strong> · เงินเข้า <strong>{money(result.totals.incoming)}</strong> · เงินออก <strong>{money(result.totals.outgoing)}</strong></p>
   <p>ยอดปิดในระบบ <strong>{money(result.totals.closing)}</strong> · ยอดปิดจาก statement <strong>{money(result.statement)}</strong></p>
   {result.totals.closing !== result.statement && <p>ส่วนต่าง (ระบบ − statement) <strong>{money(result.totals.closing - result.statement)}</strong></p>}
   <Link href={result.transactions}>ตรวจรายการบัญชีในงวดนี้</Link>
  </div>}
 </section>;
}

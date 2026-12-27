const thbFormatter = new Intl.NumberFormat("th-TH", {
  style: "currency",
  currency: "THB",
});

const bangkokDateFormatter = new Intl.DateTimeFormat("en-CA", {
  timeZone: "Asia/Bangkok",
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
});

export function formatBaht(satang: number): string {
  return thbFormatter.format(satang / 100);
}

export function todayBangkok(): string {
  return bangkokDateFormatter.format(new Date());
}

export function parseBahtToSatang(raw: string): number | null {
  const cleaned = raw.trim().replace(/,/g, "").replace(/฿/g, "").trim();
  if (!/^\d+(?:\.\d{1,2})?$/.test(cleaned)) return null;
  const [whole, frac = ""] = cleaned.split(".");
  const satang = Number(whole) * 100 + Number(frac.padEnd(2, "0"));
  if (!Number.isSafeInteger(satang) || satang <= 0 || satang > 100_000_000_000) {
    return null;
  }
  return satang;
}

/**
 * Dates shown to people are ALWAYS dd/mm/yyyy (screens, emails, exports).
 * Never dd-mm-yyyy or the US month/day order.
 */

/** 'YYYY-MM-DD' -> 'dd/mm/yyyy'. null (a lifetime certificate's expiry) -> 'Lifetime'. */
export function formatDMY(isoDate: string | null | undefined, lifetimeText = 'Lifetime'): string {
  if (!isoDate) return lifetimeText;
  const [y, m, d] = isoDate.slice(0, 10).split('-');
  return `${d}/${m}/${y}`;
}

/** Timestamp -> dd/mm/yyyy in this PC's time zone (Riyadh on the client PC). */
export function formatTimestampDMY(iso: string): string {
  const date = new Date(iso);
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${pad(date.getDate())}/${pad(date.getMonth() + 1)}/${date.getFullYear()}`;
}

/** Today as 'YYYY-MM-DD' in this PC's time zone (for date inputs). */
export function todayISO(): string {
  const now = new Date();
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

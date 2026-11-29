/** One way to show money and dates everywhere on screen. Input fields keep plain values (see formatSignedMinor). */

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** Integer cents as "83,801.77" (a real minus sign for negatives), optionally followed by a currency code. Exact: no
 * floating point, so amounts beyond 2^53 cents are not possible here anyway and smaller ones never round. */
export function moneyText(minor: number, currency?: string): string {
  const magnitude = Math.abs(minor);
  const whole = String(Math.floor(magnitude / 100)).replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  const text = `${minor < 0 ? "−" : ""}${whole}.${String(magnitude % 100).padStart(2, "0")}`;
  return currency ? `${text} ${currency}` : text;
}

/** "2026-11-20" as "Nov 20, 2026". Read from the text itself, so a time zone can never move it a day. */
export function dateText(iso: string): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso);
  if (!match) return iso;
  const month = Number(match[2]);
  const day = Number(match[3]);
  if (month < 1 || month > 12 || day < 1 || day > 31) return iso;
  return `${MONTHS[month - 1]} ${day}, ${match[1]}`;
}

/** A timestamp (when an import ran, when rows were posted) in local time: "Nov 20, 2026, 3:04 PM". */
export function dateTimeText(timestamp: string): string {
  const when = new Date(timestamp);
  if (Number.isNaN(when.getTime())) return timestamp;
  const hours = when.getHours();
  const time = `${hours % 12 || 12}:${String(when.getMinutes()).padStart(2, "0")} ${hours < 12 ? "AM" : "PM"}`;
  return `${MONTHS[when.getMonth()]} ${when.getDate()}, ${when.getFullYear()}, ${time}`;
}

export const fmtNumber = (n) => new Intl.NumberFormat().format(Math.round(n ?? 0));

export const fmtCompact = (n) =>
  new Intl.NumberFormat(undefined, { notation: "compact", maximumFractionDigits: 1 }).format(n ?? 0);

export const fmtDate = (iso) =>
  iso ? new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric", year: "numeric" }).format(new Date(iso)) : "—";

export const fmtDateTime = (iso) =>
  new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }).format(new Date(iso));

export const fmtDay = (day) =>
  new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric" }).format(new Date(`${day}T00:00:00Z`));

export const fmtDelta = (n) => (n == null ? null : `${n > 0 ? "+" : ""}${Math.round(n)}%`);

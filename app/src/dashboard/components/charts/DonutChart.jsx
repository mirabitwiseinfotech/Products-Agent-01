import { SVG_FONT, SVG_GRID, SVG_TEXT, SVG_TEXT_STRONG, TONE } from "../../lib/tokens";

/** Ring chart. `percent` 0-100. */
export function DonutChart({ percent = 0, tone = "brand", label, size = 180 }) {
  const r = 42;
  const c = 2 * Math.PI * r;
  const p = Math.max(0, Math.min(100, percent));
  return (
    <svg viewBox="0 0 100 100" width={size} height={size} role="img" aria-label={`${p}% ${label ?? ""}`}>
      <circle cx="50" cy="50" r={r} fill="none" stroke={SVG_GRID} strokeWidth="11" />
      <circle
        cx="50" cy="50" r={r} fill="none" stroke={TONE[tone]} strokeWidth="11" strokeLinecap="round"
        strokeDasharray={`${(p / 100) * c} ${c}`} transform="rotate(-90 50 50)"
      />
      <text x="50" y="51" textAnchor="middle" fontFamily={SVG_FONT} fontSize="17" fontWeight="650" fill={SVG_TEXT_STRONG}>
        {Math.round(p)}%
      </text>
      {label && (
        <text x="50" y="63" textAnchor="middle" fontFamily={SVG_FONT} fontSize="7.5" fill={SVG_TEXT}>
          {label}
        </text>
      )}
    </svg>
  );
}

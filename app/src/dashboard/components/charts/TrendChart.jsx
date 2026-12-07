import { fmtDay } from "../../lib/format";
import { SVG_FONT, SVG_GRID, SVG_ON_FILL, SVG_TEXT, TONE } from "../../lib/tokens";

const W = 560, H = 250, L = 40, R = 52, T = 14, B = 30;

function path(values, x, y) {
  let d = "";
  values.forEach((v, i) => {
    if (v == null) return;
    d += `${d ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)} `;
  });
  return d;
}

function Pill({ x, y, value, fill }) {
  return (
    <g>
      <rect x={x + 6} y={y - 10} width="40" height="20" rx="6" fill={fill} />
      <text x={x + 26} y={y + 4} textAnchor="middle" fontFamily={SVG_FONT} fontSize="11" fontWeight="600" fill={SVG_ON_FILL}>
        {Math.round(value)}%
      </text>
    </g>
  );
}

/** Store readiness vs platform average, built from live daily snapshots. */
export function TrendChart({ labels, store, benchmark }) {
  const n = labels.length;
  const x = (i) => L + (n <= 1 ? (W - L - R) / 2 : (i / (n - 1)) * (W - L - R));
  const y = (v) => T + (1 - v / 100) * (H - T - B);
  const ticks = [0, 25, 50, 75, 100];
  const every = Math.max(1, Math.ceil(n / 5));
  const lastStore = n - 1;
  const lastBench = benchmark ? benchmark.map((v, i) => (v == null ? -1 : i)).reduce((a, b) => Math.max(a, b), -1) : -1;
  const area = n > 1 ? `${path(store, x, y)}L${x(n - 1)},${y(0)} L${x(0)},${y(0)} Z` : "";

  return (
    <svg viewBox={`0 0 ${W} ${H}`} width="100%" role="img" aria-label="Product readiness trend">
      {ticks.map((t) => (
        <g key={t}>
          <line x1={L} x2={W - R + 10} y1={y(t)} y2={y(t)} stroke={SVG_GRID} strokeDasharray="3 4" />
          <text x={L - 8} y={y(t) + 4} textAnchor="end" fontFamily={SVG_FONT} fontSize="11" fill={SVG_TEXT}>{t}%</text>
        </g>
      ))}
      {labels.map((d, i) =>
        i % every === 0 || i === n - 1 ? (
          <text key={d} x={x(i)} y={H - 8} textAnchor="middle" fontFamily={SVG_FONT} fontSize="11" fill={SVG_TEXT}>{fmtDay(d)}</text>
        ) : null,
      )}
      {area && <path d={area} fill={TONE.brand} fillOpacity="0.08" />}
      {benchmark && <path d={path(benchmark, x, y)} fill="none" stroke={TONE.neutral} strokeWidth="2.5" strokeLinejoin="round" />}
      <path d={path(store, x, y)} fill="none" stroke={TONE.brand} strokeWidth="2.5" strokeLinejoin="round" strokeLinecap="round" />
      {store.map((v, i) => (
        <circle key={labels[i]} cx={x(i)} cy={y(v)} r={i === lastStore ? 4.5 : 2.5} fill={TONE.brand} />
      ))}
      <Pill x={x(lastStore)} y={y(store[lastStore])} value={store[lastStore]} fill={TONE.brand} />
      {lastBench >= 0 && <Pill x={x(lastBench)} y={y(benchmark[lastBench])} value={benchmark[lastBench]} fill={TONE.neutral} />}
    </svg>
  );
}

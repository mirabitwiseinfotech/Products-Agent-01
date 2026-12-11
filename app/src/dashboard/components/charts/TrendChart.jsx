import { fmtDay } from "../../lib/format";
import { SVG_FONT, SVG_GRID, SVG_ON_FILL, SVG_TEXT, TONE } from "../../lib/tokens";

const W = 560, H = 250, L = 40, R = 52, T = 14, B = 30;


function path(values, x, y) {
  let d = "";
  const valid = values
    .map((v, i) => ({ v, i }))
    .filter(({ v }) => v != null && Number.isFinite(v));

  valid.forEach(({ v, i }, index) => {
    const px = x(i);
    const py = y(v);

    if (index === 0) {
      d = `M${px.toFixed(1)},${py.toFixed(1)} `;
      return;
    }

    const previous = valid[index - 1];
    const prevX = x(previous.i);
    const prevY = y(previous.v);
    const midX = (prevX + px) / 2;

    // Small alternating zigzag between daily points
    const offset = index % 2 === 0 ? -5 : 5;
    const midY = (prevY + py) / 2 + offset;

    d += `L${midX.toFixed(1)},${midY.toFixed(1)} `;
    d += `L${px.toFixed(1)},${py.toFixed(1)} `;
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

/** Store readiness vs platform average, built from live daily snapshots. */
export function TrendChart({ labels, store, benchmark }) {
  const n = labels.length;
  const chartHeight = H - T - B;
  const chartWidth = W - L - R;
  const groupWidth = n > 0 ? chartWidth / n : 0;
  const barWidth = Math.min(12, groupWidth * 0.25);

  const x = (i) => L + (i + 0.5) * groupWidth;
  const y = (v) => T + (1 - v / 100) * chartHeight;
  const ticks = [0, 25, 50, 75, 100];
  const every = Math.max(1, Math.ceil(n / 5));

  const lastStore = store.length - 1;
  const lastBench = benchmark
    ? benchmark.map((v, i) => (v == null ? -1 : i))
      .reduce((a, b) => Math.max(a, b), -1)
    : -1;

  return (
    <svg viewBox={`0 0 ${W} ${H}`} width="100%" role="img" aria-label="Product readiness trend">
      {ticks.map((t) => (
        <g key={t}>
          <line
            x1={L}
            x2={W - R + 10}
            y1={y(t)}
            y2={y(t)}
            stroke={SVG_GRID}
            strokeDasharray="3 4"
          />
          <text
            x={L - 8}
            y={y(t) + 4}
            textAnchor="end"
            fontFamily={SVG_FONT}
            fontSize="11"
            fill={SVG_TEXT}
          >
            {t}%
          </text>
        </g>
      ))}

      {labels.map((d, i) =>
        i % every === 0 || i === n - 1 ? (
          <text
            key={d}
            x={x(i)}
            y={H - 8}
            textAnchor="middle"
            fontFamily={SVG_FONT}
            fontSize="11"
            fill={SVG_TEXT}
          >
            {fmtDay(d)}
          </text>
        ) : null
      )}

      {/* Store readiness bars */}
      {store.map((v, i) =>
        v == null || !Number.isFinite(v) ? null : (
          <rect
            key={`store-${labels[i]}`}
            x={x(i) - barWidth}
            y={y(v)}
            width={barWidth}
            height={Math.max(0, y(0) - y(v))}
            rx="3"
            fill={TONE.brand}
          />
        )
      )}

      {/* Platform benchmark bars */}
      {benchmark && benchmark.map((v, i) =>
        v == null || !Number.isFinite(v) ? null : (
          <rect
            key={`benchmark-${labels[i]}`}
            x={x(i) + 2}
            y={y(v)}
            width={barWidth}
            height={Math.max(0, y(0) - y(v))}
            rx="3"
            fill={TONE.neutral}
          />
        )
      )}

    
{/* Percentage labels for every store bar */}
{store.map((v, i) =>
  v == null || !Number.isFinite(v) ? null : (
    <text
      key={`store-label-${labels[i]}`}
      x={x(i) - barWidth / 2}
      y={Math.max(T + 10, y(v) - 7)}
      textAnchor="middle"
      fontFamily={SVG_FONT}
      fontSize="10"
      fontWeight="600"
      fill={SVG_TEXT}
    >
      {Math.round(v)}%
    </text>
  )
)}

{/* Percentage labels for every benchmark bar */}
{benchmark && benchmark.map((v, i) =>
  v == null || !Number.isFinite(v) ? null : (
    <text
      key={`benchmark-label-${labels[i]}`}
      x={x(i) + barWidth / 2 + 2}
      y={Math.max(T + 10, y(v) - 7)}
      textAnchor="middle"
      fontFamily={SVG_FONT}
      fontSize="10"
      fontWeight="600"
      fill={SVG_TEXT}
    >
      {Math.round(v)}%
    </text>
  )
)}

      
    </svg>
  );
}
      

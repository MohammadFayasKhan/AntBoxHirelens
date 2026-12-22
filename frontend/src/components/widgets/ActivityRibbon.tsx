/*
 * ActivityRibbon.tsx
 * Interactive scrubbable score curve widget adapted for inspecting the top shortlist
 * score distribution across ranks using mouse drag, hover, or keyboard arrow keys.
 */
import { useId, useMemo, useState, type CSSProperties } from 'react';
import { BarChart3, TrendingUp } from 'lucide-react';
import './ActivityRibbon.css';

export interface ActivityPoint {
  label: string;
  value: number;
}

const clamp = (i: number, n: number) => Math.max(0, Math.min(n - 1, Math.round(i)));

function buildCurve(data: ActivityPoint[]) {
  const values = data.map((p) => Math.max(0, p.value));
  const peak = values.reduce((m, v) => Math.max(m, v), 0) || 1;
  const order = 10 ** Math.floor(Math.log10(peak));
  const top = Math.max(peak, Math.ceil(peak / order) * order);
  const last = values.length - 1;
  const y = values.map((v) => 100 - (v / top) * 100);
  const tangent = y.map((v, i) => {
    const left = v - (y[i - 1] ?? v);
    const right = (y[i + 1] ?? v) - v;
    if (i === 0) return right;
    if (i === last) return left;
    return left * right > 0 ? (2 * left * right) / (left + right) : 0;
  });
  const step = 1000 / Math.max(1, last);
  const d = y
    .map((v, i) => {
      if (i === 0) return `M0 ${v}`;
      return `C${(i - 2 / 3) * step} ${y[i - 1] + tangent[i - 1] / 3} ${(i - 1 / 3) * step} ${
        v - tangent[i] / 3
      } ${i * step} ${v}`;
    })
    .join('');
  const sampleY = (f: number) => {
    if (last < 1) return y[0] ?? 100;
    const i = Math.min(Math.floor(f * last), last - 1);
    const u = f * last - i;
    return (
      y[i] +
      (y[i + 1] - y[i]) * u * u * (3 - 2 * u) +
      u * (1 - u) * ((1 - u) * tangent[i] - u * tangent[i + 1])
    );
  };
  return { d: last === 0 ? `M0 ${y[0]}H1000` : d, sampleY, top };
}

export function ActivityRibbon({
  data,
  label = 'Shortlist score curve',
  unit = 'score',
  color = '#9333ea',
  height = 108,
  formatValue = (v: number) => v.toFixed(3),
}: {
  data: ActivityPoint[];
  label?: string;
  unit?: string;
  color?: string;
  height?: number;
  formatValue?: (v: number) => string;
}) {
  const n = data.length;
  const [selected, setSelected] = useState(0);
  const safeIdx = clamp(selected, Math.max(1, n));
  const id = useId().replace(/:/g, '');
  const curve = useMemo(() => buildCurve(data), [data]);

  if (!n) return null;

  const fraction = n > 1 ? safeIdx / (n - 1) : 0.5;
  const current = data[safeIdx];
  const prev = data[safeIdx - 1]?.value;
  const delta = prev && prev > 0 ? ((current.value - prev) / prev) * 100 : null;

  const pickAt = (e: React.PointerEvent<HTMLDivElement>) => {
    const bounds = e.currentTarget.getBoundingClientRect();
    if (bounds.width > 0) {
      setSelected(clamp(((n - 1) * (e.clientX - bounds.left)) / bounds.width, n));
    }
  };

  return (
    <div
      className="activity-ribbon w-full"
      style={
        {
          '--ac-ink': color,
          '--ac-x': `${fraction * 100}%`,
          '--ac-y': `${curve.sampleY(fraction)}%`,
        } as CSSProperties
      }
    >
      <div className="flex items-center justify-between gap-2">
        <span className="flex items-center gap-1.5 text-xs font-medium text-ink-secondary dark:text-slate-300">
          <BarChart3 className="h-3.5 w-3.5" />
          {label}
        </span>
        {delta !== null && (
          <span className="inline-flex items-center gap-1 rounded-md bg-accent-50 px-2 py-0.5 text-[11px] font-semibold text-accent-700 dark:bg-accent-700/25 dark:text-accent-200">
            <TrendingUp className="h-3 w-3" />
            {delta >= 0 ? '+' : ''}
            {delta.toFixed(1)}%
          </span>
        )}
      </div>

      <div className="mt-1 mb-4 flex items-baseline gap-2">
        <span className="font-mono text-2xl font-semibold tracking-tight tabular-nums">
          {formatValue(current.value)}
        </span>
        <span className="text-xs text-ink-secondary dark:text-slate-400">
          {unit} · {current.label}
        </span>
      </div>

      <div className="mb-6 flex gap-3 text-[11px]">
        <div
          role="slider"
          aria-label={label}
          aria-valuetext={`${current.label}, ${formatValue(current.value)} ${unit}`}
          aria-valuenow={safeIdx}
          aria-valuemin={0}
          aria-valuemax={n - 1}
          tabIndex={0}
          className="activity-ribbon__plot"
          style={{ height }}
          onPointerMove={(e) => {
            if (e.pointerType === 'mouse' || e.currentTarget.hasPointerCapture(e.pointerId)) {
              pickAt(e);
            }
          }}
          onPointerDown={(e) => {
            e.currentTarget.setPointerCapture(e.pointerId);
            pickAt(e);
          }}
          onKeyDown={(e) => {
            if (e.key === 'ArrowRight' || e.key === 'ArrowUp') {
              e.preventDefault();
              setSelected((i) => clamp(i + 1, n));
            } else if (e.key === 'ArrowLeft' || e.key === 'ArrowDown') {
              e.preventDefault();
              setSelected((i) => clamp(i - 1, n));
            }
          }}
        >
          {[0, 50, 100].map((pct) => (
            <span
              key={pct}
              aria-hidden="true"
              className="activity-ribbon__guide"
              style={{ top: `${pct}%` }}
            />
          ))}
          <svg
            aria-hidden="true"
            className="absolute inset-0 h-full w-full overflow-visible"
            viewBox="0 0 1000 100"
            preserveAspectRatio="none"
            fill="none"
          >
            <defs>
              <linearGradient id={id} x1="0" x2="0" y1="0" y2="100" gradientUnits="userSpaceOnUse">
                <stop stopColor={color} stopOpacity="0.34" />
                <stop offset="1" stopColor={color} stopOpacity="0.02" />
              </linearGradient>
            </defs>
            <path
              d={curve.d}
              vectorEffect="non-scaling-stroke"
              stroke="currentColor"
              opacity="0.18"
              strokeWidth="2"
              strokeLinecap="round"
            />
            <g style={{ clipPath: 'inset(-10% calc(100% - var(--ac-x)) -10% -1%)' }}>
              <path d={`${curve.d}L1000 100H0Z`} fill={`url(#${id})`} />
              <path
                d={curve.d}
                vectorEffect="non-scaling-stroke"
                stroke={color}
                strokeWidth="2.4"
                strokeLinecap="round"
              />
            </g>
          </svg>
          <div className="activity-ribbon__hairline" aria-hidden="true" />
          <div className="activity-ribbon__point" aria-hidden="true" />
          <span className="activity-ribbon__stamp" aria-hidden="true">
            {current.label}
          </span>
        </div>
      </div>
    </div>
  );
}

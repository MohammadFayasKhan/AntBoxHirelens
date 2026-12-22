/*
 * ContextMeter.tsx
 * Radial segmented breakdown dial showing mutually exclusive student cohort buckets
 * (Shortlisted, Eligible Reserve, Ready Outside REQ, Held for Review) summing to 300/300.
 */
import { useId, useState } from 'react';
import { ChevronDown } from 'lucide-react';
import './ContextMeter.css';

export interface ContextMeterItem {
  label: string;
  value: number;
  color?: string;
}

const PALETTE = ['#9333ea', '#10b981', '#f59e0b', '#6366f1'];

export function ContextMeter({
  items,
  limit,
  title = 'Cohort Breakdown',
  unit = 'candidates',
  defaultOpen = true,
  segments = 44,
}: {
  items: ContextMeterItem[];
  limit: number;
  title?: string;
  unit?: string;
  defaultOpen?: boolean;
  segments?: number;
}) {
  const [open, setOpen] = useState(defaultOpen);
  const [activeIdx, setActiveIdx] = useState<number>(-1);
  const id = useId();
  const max = Math.max(1, limit);
  const count = Math.max(16, Math.min(72, segments));

  const data = items.map((item, i) => ({
    ...item,
    value: Math.max(0, Math.round(item.value)),
    color: item.color ?? PALETTE[i % PALETTE.length],
  }));

  let running = 0;
  const ends = data.map((item) => {
    running += item.value;
    return running / max;
  });

  const chosen = activeIdx >= 0 ? data[activeIdx] : undefined;
  const pct = Math.min(100, Math.round(((chosen?.value ?? running) / max) * 100));

  return (
    <div className="context-meter w-full">
      <div className="context-meter__panel">
        <button
          type="button"
          className="context-meter__toggle"
          aria-expanded={open}
          aria-controls={id}
          onClick={() => setOpen((v) => !v)}
        >
          <span className="context-meter__dial" aria-hidden="true">
            <svg viewBox="0 0 80 80" width="100%" height="100%">
              {Array.from({ length: count }, (_, i) => {
                const owner = ends.findIndex((end) => end > (i + 0.5) / count);
                const seg = data[owner];
                const lit = chosen && owner === activeIdx;
                return (
                  <g key={i} transform={`rotate(${(360 * i) / count} 40 40)`}>
                    <line
                      x1="40"
                      y1="4"
                      x2="40"
                      y2={lit ? 15 : 12}
                      stroke={seg?.color ?? 'var(--cm-empty)'}
                      strokeWidth={Math.min(4.8, 132 / count)}
                      strokeLinecap="round"
                      opacity={chosen && !lit ? 0.25 : 1}
                    />
                  </g>
                );
              })}
            </svg>
            <span className="context-meter__percent">{pct}%</span>
          </span>
          <span className="min-w-0 flex-1">
            <span className="block truncate text-xs font-semibold">
              {chosen?.label ?? title}
            </span>
            <span className="mt-0.5 block truncate text-[11px] text-ink-secondary dark:text-slate-400">
              {chosen
                ? `${chosen.value.toLocaleString()} ${unit}`
                : `${running.toLocaleString()} / ${max.toLocaleString()} ${unit}`}
            </span>
          </span>
          <ChevronDown
            className={`h-4 w-4 shrink-0 text-ink-secondary transition-transform duration-200 ${
              open ? 'rotate-180 text-accent-500' : ''
            }`}
          />
        </button>

        {open && (
          <div id={id} className="animate-panel-open">
            <div className="context-meter__list" onPointerLeave={() => setActiveIdx(-1)}>
              {data.map((item, i) => (
                <button
                  key={item.label}
                  type="button"
                  className="context-meter__row"
                  data-active={activeIdx === i}
                  onPointerEnter={() => setActiveIdx(i)}
                  onClick={() => setActiveIdx((cur) => (cur === i ? -1 : i))}
                >
                  <span
                    className="h-2.5 w-2.5 shrink-0 rounded-sm"
                    style={{ background: item.color }}
                  />
                  <span className="min-w-0 flex-1 truncate">{item.label}</span>
                  <span className="context-meter__bar">
                    <span
                      className="context-meter__fill"
                      style={{
                        width: `${Math.min(100, (item.value / max) * 100)}%`,
                        background: item.color,
                        opacity: chosen && activeIdx !== i ? 0.4 : 1,
                      }}
                    />
                  </span>
                  <span className="w-10 text-right font-mono text-[11px] font-semibold tabular-nums">
                    {item.value.toLocaleString()}
                  </span>
                </button>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

/*
 * ThoughtLine.tsx
 * Compact animated thinking indicator displayed inside the chat stream while the
 * assistant executes verified DuckDB tool calls and composes an evidence-backed reply.
 */
import { useEffect, useState } from 'react';
import { Check, ChevronDown, Sparkles } from 'lucide-react';
import './ThoughtLine.css';

export function ThoughtLine({
  steps,
  working = true,
  label = 'Thinking',
}: {
  steps: string[];
  working?: boolean;
  label?: string;
}) {
  const [open, setOpen] = useState(true);
  const [tenths, setTenths] = useState(0);

  useEffect(() => {
    if (!working) return;
    setTenths(0);
    const start = performance.now();
    const id = setInterval(() => {
      setTenths(Math.floor((performance.now() - start) / 100));
    }, 100);
    return () => clearInterval(id);
  }, [working]);

  return (
    <div className="thought-line rounded-2xl border border-accent-200/80 bg-accent-50/70 px-3.5 py-2.5 text-accent-700 backdrop-blur-sm dark:border-accent-700/40 dark:bg-accent-700/15 dark:text-accent-200">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        className="flex items-center gap-2 text-left text-xs font-semibold"
      >
        <Sparkles className={`h-3.5 w-3.5 text-accent-500 ${working ? 'animate-pulse' : ''}`} />
        <span className={working ? 'thought-line__shimmer' : ''}>{label}</span>
        <span className="rounded-md bg-white/80 px-1.5 py-0.5 font-mono text-[10px] tabular-nums text-accent-700 dark:bg-surface-dark/70 dark:text-accent-200">
          {(tenths / 10).toFixed(1)}s
        </span>
        <ChevronDown
          className={`h-3.5 w-3.5 opacity-60 transition-transform duration-200 ${
            open ? 'rotate-180' : ''
          }`}
        />
      </button>

      {open && steps.length > 0 && (
        <div className="animate-panel-open mt-2 space-y-1.5 pl-1 text-[11px] font-normal">
          {steps.map((step, i) => {
            const done = !working || i < steps.length - 1;
            return (
              <div key={`${step}-${i}`} className="flex items-center gap-2">
                {done ? (
                  <Check className="h-3 w-3 shrink-0 text-success" />
                ) : (
                  <span className="thought-line__pulse mx-[2.5px]" aria-hidden="true" />
                )}
                <span className={done ? 'opacity-65' : 'font-medium'}>{step}</span>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

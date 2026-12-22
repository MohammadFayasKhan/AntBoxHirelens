/*
 * ui.tsx
 * Reusable UI primitives tailored to the AntBox lavender/violet design system:
 *   - `Card`: equal-height friendly container with optional independently scrollable body.
 *   - `Badge`: semantic status pill (neutral, accent, success, warning, danger).
 *   - `MetricTile`: animated numeric KPI card with pointer spotlight hover.
 *   - `GlassSelect`: accessible frosted dropdown replacing chunky native `<select>` menus.
 */
import { useEffect, useRef, useState, type ReactNode } from 'react';
import { Check, ChevronDown } from 'lucide-react';
import { AnimatedNumber, SpotlightCard } from './widgets/MotionPrimitives';

export function Badge({
  children,
  tone = 'neutral',
}: {
  children: ReactNode;
  tone?: 'neutral' | 'success' | 'warning' | 'danger' | 'info' | 'accent' | 'dark';
}) {
  const styles: Record<string, string> = {
    neutral:
      'bg-surface-muted text-ink-secondary border-line dark:bg-surface-dark-muted dark:text-slate-300 dark:border-line-dark',
    success:
      'bg-success-soft text-success border-success/20 dark:bg-emerald-950/60 dark:text-emerald-300 dark:border-emerald-800',
    warning:
      'bg-warning-soft text-warning border-warning/25 dark:bg-amber-950/60 dark:text-amber-300 dark:border-amber-800',
    danger:
      'bg-danger-soft text-danger border-danger/25 dark:bg-rose-950/60 dark:text-rose-300 dark:border-rose-800',
    info:
      'bg-sky-50 text-sky-700 border-sky-200 dark:bg-sky-950/60 dark:text-sky-300 dark:border-sky-800',
    accent:
      'bg-accent-50 text-accent-600 border-accent-200 dark:bg-accent-700/30 dark:text-accent-200 dark:border-accent-700/60',
    dark:
      'bg-ink text-white border-transparent dark:bg-slate-100 dark:text-ink',
  };
  return (
    <span
      className={`inline-flex items-center whitespace-nowrap rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${styles[tone]}`}
    >
      {children}
    </span>
  );
}

export function Card({
  title,
  subtitle,
  action,
  children,
  className = '',
  bodyClassName = '',
}: {
  title?: string;
  subtitle?: string;
  action?: ReactNode;
  children: ReactNode;
  className?: string;
  bodyClassName?: string;
}) {
  return (
    <section
      className={`min-w-0 rounded-2xl border border-line bg-white shadow-card transition-all duration-200 hover:shadow-card-hover dark:border-line-dark dark:bg-surface-dark ${className}`}
    >
      {(title || action) && (
        <div className="flex shrink-0 flex-wrap items-start justify-between gap-3 px-4 pt-4 pb-2.5 sm:px-6 sm:pt-5 sm:pb-3">
          <div className="min-w-0">
            {title && (
              <h2 className="text-[15px] font-semibold tracking-tight text-ink dark:text-ink-dark">
                {title}
              </h2>
            )}
            {subtitle && (
              <p className="mt-0.5 text-xs text-ink-secondary dark:text-slate-400">{subtitle}</p>
            )}
          </div>
          {action}
        </div>
      )}
      <div
        className={`${title || action ? 'px-4 pb-4 pt-1 sm:px-6 sm:pb-6' : 'p-4 sm:p-6'} ${bodyClassName}`}
      >
        {children}
      </div>
    </section>
  );
}

export function MetricTile({
  label,
  value,
  hint,
  tone = 'neutral',
}: {
  label: string;
  value: string | number;
  hint?: string;
  tone?: 'neutral' | 'success' | 'warning' | 'danger' | 'accent';
}) {
  const accent: Record<string, string> = {
    neutral: 'text-ink dark:text-ink-dark',
    success: 'text-success dark:text-emerald-400',
    warning: 'text-warning dark:text-amber-400',
    danger: 'text-danger dark:text-rose-400',
    accent: 'text-accent-600 dark:text-accent-300',
  };
  return (
    <SpotlightCard className="card-lift rounded-2xl border border-line bg-white p-5 shadow-card hover:border-accent-300/60 hover:shadow-card-hover dark:border-line-dark dark:bg-surface-dark">
      <p className="text-xs font-medium text-ink-secondary dark:text-slate-400">{label}</p>
      <p className={`mt-2 text-2xl font-semibold tabular-nums tracking-tight ${accent[tone]}`}>
        {typeof value === 'number' ? <AnimatedNumber value={value} /> : value}
      </p>
      {hint && <p className="mt-1 text-xs text-ink-secondary dark:text-slate-400">{hint}</p>}
    </SpotlightCard>
  );
}

/** 5-dot orange evidence score indicator inspired by the reference design. */
export function ScoreDots({ score, total = 5 }: { score: number; total?: number }) {
  const clamped = Math.max(0, Math.min(1, score));
  const filled = Math.round(clamped * total);
  return (
    <div
      className="inline-flex items-center gap-1"
      aria-label={`Evidence score ${Math.round(clamped * 100)} percent`}
    >
      {Array.from({ length: total }).map((_, idx) => (
        <span
          key={idx}
          className={`h-2.5 w-2.5 rounded-full ${
            idx < filled ? 'bg-accent-500' : 'bg-[#EAEAE6] dark:bg-slate-700'
          }`}
        />
      ))}
    </div>
  );
}

export interface FunnelStage {
  label: string;
  count: number;
}

const DOT_RAMP = [
  '#E9D5FF',
  '#DEC2FD',
  '#D0A5FA',
  '#C084FC',
  '#A855F7',
  '#9333EA',
  '#9333EA',
  '#7E22CE',
];

/**
 * 5-stage orange dot-matrix recruitment funnel driven strictly by real backend counts
 * for a single clearly identified requirement.
 */
export function DotMatrixFunnel({ stages, maxDots = 8 }: { stages: FunnelStage[]; maxDots?: number }) {
  const maxVal = Math.max(1, ...stages.map((s) => s.count));
  const scaleTicks = [0.1, 0.25, 0.5, 0.75, 1].map((ratio) => Math.round(maxVal * ratio));
  return (
    <div className="space-y-2.5" role="img" aria-label="Recruitment funnel for selected requirement">
      {stages.map((stage) => {
        const filled =
          stage.count === 0 ? 0 : Math.max(1, Math.round((stage.count / maxVal) * maxDots));
        return (
          <div
            key={stage.label}
            className="flex flex-col-reverse gap-1.5 sm:grid sm:grid-cols-[1fr_auto] sm:items-center sm:gap-4"
          >
            <div className="grid min-w-0 grid-cols-8 gap-1 sm:gap-2">
              {Array.from({ length: maxDots }).map((_, colIdx) => {
                const isActive = colIdx < filled;
                const rampColor = DOT_RAMP[Math.min(colIdx, DOT_RAMP.length - 1)];
                return (
                  <span
                    key={colIdx}
                    style={{ backgroundColor: isActive ? rampColor : undefined }}
                    title={`${stage.label}: ${stage.count}`}
                    className={`aspect-square w-full max-w-[34px] rounded-full transition-opacity duration-200 ${
                      isActive ? '' : 'bg-[#EFEFED] dark:bg-surface-dark-muted'
                    }`}
                  />
                );
              })}
            </div>
            <div className="flex items-baseline justify-between gap-2 sm:block sm:w-44 sm:text-right">
              <p className="text-xs font-medium text-ink dark:text-ink-dark">{stage.label}</p>
              <p className="text-[11px] font-semibold tabular-nums text-ink-secondary dark:text-slate-400">
                {stage.count.toLocaleString()}
              </p>
            </div>
          </div>
        );
      })}
      <div className="hidden grid-cols-[1fr_auto] gap-4 pt-1 sm:grid" aria-hidden="true">
        <div className="flex justify-between px-1 text-[11px] tabular-nums text-ink-secondary dark:text-slate-500">
          {scaleTicks.map((tick, idx) => (
            <span key={idx}>{tick.toLocaleString()}</span>
          ))}
        </div>
        <div className="w-44" />
      </div>
    </div>
  );
}

export function SkeletonBlock({ className = '' }: { className?: string }) {
  return <div className={`skeleton-shimmer rounded-2xl ${className}`} aria-hidden="true" />;
}

export function DashboardSkeleton() {
  return (
    <div className="space-y-5" aria-label="Loading overview">
      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <SkeletonBlock className="h-28" />
        <SkeletonBlock className="h-28" />
        <SkeletonBlock className="h-28" />
        <SkeletonBlock className="h-28" />
      </div>
      <div className="grid gap-5 lg:grid-cols-12">
        <SkeletonBlock className="h-72 lg:col-span-7" />
        <SkeletonBlock className="h-72 lg:col-span-5" />
      </div>
    </div>
  );
}

export function TableSkeleton({ rows = 6 }: { rows?: number }) {
  return (
    <div className="space-y-2" aria-label="Loading table rows">
      {Array.from({ length: rows }).map((_, i) => (
        <SkeletonBlock key={i} className="h-11 w-full rounded-xl" />
      ))}
    </div>
  );
}

export function LoadingState({ label = 'Loading...' }: { label?: string }) {
  return (
    <div className="space-y-3 rounded-2xl border border-line bg-white p-6 shadow-card dark:border-line-dark dark:bg-surface-dark">
      <p className="text-xs font-medium text-ink-secondary dark:text-slate-400">{label}</p>
      <TableSkeleton rows={4} />
    </div>
  );
}

export function ErrorState({ message }: { message: string }) {
  return (
    <div
      role="alert"
      className="rounded-2xl border border-danger/25 bg-danger-soft px-5 py-4 text-sm text-danger dark:border-rose-900 dark:bg-rose-950/50 dark:text-rose-200"
    >
      {message}
    </div>
  );
}

export function EmptyState({ title, description }: { title: string; description: string }) {
  return (
    <div className="rounded-2xl border border-dashed border-line bg-surface-muted px-6 py-10 text-center dark:border-line-dark dark:bg-surface-dark-muted">
      <p className="text-sm font-semibold text-ink dark:text-ink-dark">{title}</p>
      <p className="mt-1 text-xs text-ink-secondary dark:text-slate-400">{description}</p>
    </div>
  );
}

export interface GlassSelectOption {
  value: string;
  label: string;
  description?: string;
}

/**
 * Custom iOS-style frosted glass dropdown replacing clunky native <select> popups.
 */
export function GlassSelect({
  value,
  onChange,
  options,
  ariaLabel,
  placeholder = 'Select…',
  size = 'sm',
  fullWidth = false,
  align = 'left',
}: {
  value: string;
  onChange: (value: string) => void;
  options: GlassSelectOption[];
  ariaLabel: string;
  placeholder?: string;
  size?: 'xs' | 'sm';
  fullWidth?: boolean;
  align?: 'left' | 'right';
}) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const onOutside = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false);
    };
    document.addEventListener('mousedown', onOutside);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onOutside);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);

  const selected = options.find((o) => o.value === value);

  return (
    <div
      ref={rootRef}
      className={`relative ${fullWidth ? 'w-full' : 'inline-block'}`}
    >
      <button
        type="button"
        role="combobox"
        aria-label={ariaLabel}
        aria-expanded={open}
        aria-haspopup="listbox"
        onClick={() => setOpen((v) => !v)}
        className={`btn-press flex items-center justify-between gap-2 border border-line bg-white/95 font-medium text-ink shadow-pill backdrop-blur-md transition-all hover:border-accent-400 focus:border-accent-500 focus:outline-none dark:border-line-dark dark:bg-surface-dark/95 dark:text-slate-100 ${
          fullWidth ? 'w-full rounded-xl px-3.5 py-2 text-xs' : 'rounded-full px-3.5 py-1.5'
        } ${size === 'xs' ? 'text-xs' : 'text-xs'}`}
      >
        <span className="truncate">{selected?.label ?? placeholder}</span>
        <ChevronDown
          className={`h-3.5 w-3.5 shrink-0 text-ink-secondary transition-transform duration-200 dark:text-slate-400 ${
            open ? 'rotate-180 text-accent-500' : ''
          }`}
        />
      </button>

      {open && (
        <div
          role="listbox"
          aria-label={ariaLabel}
          className={`animate-dropdown-in absolute z-50 mt-1.5 max-h-72 min-w-[210px] overflow-y-auto rounded-2xl border border-line/90 bg-white/95 p-1.5 shadow-2xl backdrop-blur-2xl dark:border-line-dark dark:bg-surface-dark/95 ${
            fullWidth ? 'left-0 right-0' : align === 'right' ? 'right-0' : 'left-0'
          }`}
        >
          {options.map((opt) => {
            const isSelected = opt.value === value;
            return (
              <button
                key={opt.value}
                type="button"
                role="option"
                aria-selected={isSelected}
                onClick={() => {
                  onChange(opt.value);
                  setOpen(false);
                }}
                className={`flex w-full items-center justify-between gap-2.5 rounded-xl px-3 py-2 text-left text-xs transition-all ${
                  isSelected
                    ? 'bg-accent-50 font-semibold text-accent-700 dark:bg-accent-700/25 dark:text-accent-200'
                    : 'text-ink hover:bg-surface-muted dark:text-slate-200 dark:hover:bg-surface-dark-muted'
                }`}
              >
                <div className="min-w-0 flex-1">
                  <span className="block truncate">{opt.label}</span>
                  {opt.description && (
                    <span className="block truncate text-[10px] font-normal text-ink-secondary dark:text-slate-400">
                      {opt.description}
                    </span>
                  )}
                </div>
                {isSelected && <Check className="h-3.5 w-3.5 shrink-0 text-accent-500" />}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}

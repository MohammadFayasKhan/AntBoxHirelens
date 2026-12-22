/*
 * MotionPrimitives.tsx
 * Shared micro-interaction helpers (`SpotlightCard`, `AnimatedNumber`) that provide
 * subtle pointer-tracking light washes and smooth tabular count-up transitions while
 * respecting reduced-motion preferences.
 */
import { useEffect, useRef, useState, type CSSProperties, type ReactNode } from 'react';

/**
 * Subtle mouse-tracking radial spotlight card (inspired by React Bits SpotlightCard).
 */
export function SpotlightCard({
  children,
  className = '',
  spotlightColor = 'rgba(147, 51, 234, 0.11)',
}: {
  children: ReactNode;
  className?: string;
  spotlightColor?: string;
}) {
  const ref = useRef<HTMLDivElement | null>(null);
  const [pos, setPos] = useState({ x: 50, y: 50, active: false });

  const handleMove = (e: React.PointerEvent<HTMLDivElement>) => {
    const el = ref.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    setPos({
      x: e.clientX - rect.left,
      y: e.clientY - rect.top,
      active: true,
    });
  };

  return (
    <div
      ref={ref}
      onPointerMove={handleMove}
      onPointerLeave={() => setPos((p) => ({ ...p, active: false }))}
      className={`relative overflow-hidden ${className}`}
      style={
        {
          '--spot-x': `${pos.x}px`,
          '--spot-y': `${pos.y}px`,
          '--spot-c': spotlightColor,
        } as CSSProperties
      }
    >
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-0 transition-opacity duration-300"
        style={{
          opacity: pos.active ? 1 : 0,
          background:
            'radial-gradient(240px circle at var(--spot-x) var(--spot-y), var(--spot-c), transparent 72%)',
        }}
      />
      <div className="relative z-10">{children}</div>
    </div>
  );
}

/**
 * Smooth cubic-eased integer counter (inspired by React Bits CountUp).
 */
export function AnimatedNumber({ value }: { value: number }) {
  const viteMode = (import.meta as unknown as { env?: { MODE?: string } }).env?.MODE;
  const [display, setDisplay] = useState(viteMode === 'test' ? value : 0);

  useEffect(() => {
    if (
      viteMode === 'test' ||
      typeof window === 'undefined' ||
      window.matchMedia('(prefers-reduced-motion: reduce)').matches
    ) {
      setDisplay(value);
      return;
    }

    const from = display;
    const delta = value - from;
    if (delta === 0) return;
    const duration = 520;
    const start = performance.now();
    let raf = 0;

    const tick = (now: number) => {
      const t = Math.min(1, (now - start) / duration);
      const eased = 1 - (1 - t) ** 3;
      setDisplay(Math.round(from + delta * eased));
      if (t < 1) raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [value]);

  return <>{display.toLocaleString()}</>;
}

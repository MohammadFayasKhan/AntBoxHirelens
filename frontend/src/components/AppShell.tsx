/*
 * AppShell.tsx
 * Shared top navigation chrome matching theantbox.com branding (logo.webp,
 * violet-orchid accents, dark announcement bar, and light/dark theme toggle).
 * Intentionally keeps only two primary views (Dashboard and AI Assistant) with
 * zero sign-in wall so anyone reviewing the submission link can explore directly.
 */
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { NavLink, useLocation } from 'react-router-dom';
import { Bot, Compass, LayoutDashboard, Moon, ShieldAlert, Sun } from 'lucide-react';
import { useQuery } from '@tanstack/react-query';
import { api } from '../api/client';
import { ProductTour, TOUR_STORAGE_KEY } from './ProductTour';

// Strict two-page navigation: Dashboard and AI Assistant only.
const PRIMARY_NAV = [
  { to: '/', label: 'Dashboard', end: true, Icon: LayoutDashboard },
  { to: '/assistant', label: 'AI Assistant', end: false, Icon: Bot },
];

export function AppShell({ children }: { children: ReactNode }) {
  const location = useLocation();
  const [dark, setDark] = useState(false);
  const [tourOpen, setTourOpen] = useState(false);
  const navRef = useRef<HTMLElement | null>(null);
  const linkRefs = useRef<Array<HTMLAnchorElement | null>>([]);
  const [pillStyle, setPillStyle] = useState<{ left: number; width: number; ready: boolean }>({
    left: 0,
    width: 0,
    ready: false,
  });

  // Measure active primary nav link so the frosted segmented pill glides smoothly across switches.
  useLayoutEffect(() => {
    const activeIdx = PRIMARY_NAV.findIndex((item) =>
      item.end ? location.pathname === item.to : location.pathname.startsWith(item.to)
    );
    const activeEl = linkRefs.current[activeIdx >= 0 ? activeIdx : 0];
    if (!activeEl) return;
    setPillStyle({
      left: activeEl.offsetLeft,
      width: activeEl.offsetWidth,
      ready: true,
    });
  }, [location.pathname]);

  const dashQuery = useQuery({
    queryKey: ['dashboard-summary-shell'],
    queryFn: () => api.dashboardSummary(),
    retry: false,
  });

  // Auto-launch the dynamic spotlight tour on every fresh browser session (skipped in unit tests).
  useEffect(() => {
    const viteMode = (import.meta as unknown as { env?: { MODE?: string } }).env?.MODE;
    if (viteMode === 'test') return;
    try {
      if (window.sessionStorage.getItem(TOUR_STORAGE_KEY) !== '1') {
        const timer = window.setTimeout(() => setTourOpen(true), 450);
        return () => window.clearTimeout(timer);
      }
    } catch {
      // ignore storage unavailability
    }
    return undefined;
  }, []);

  const closeTour = () => {
    setTourOpen(false);
    try {
      window.sessionStorage.setItem(TOUR_STORAGE_KEY, '1');
    } catch {
      // ignore
    }
  };

  const toggleTheme = () => {
    const next = !dark;
    setDark(next);
    document.documentElement.classList.toggle('dark', next);
  };

  return (
    <div className="min-h-screen overflow-x-hidden text-ink dark:text-ink-dark">
      {/* Official AntBox top banner matching theantbox.com */}
      <div className="bg-[#0B1638] px-4 py-1.5 text-center text-[11px] font-medium text-white/95">
        <span className="mr-2 inline-flex items-center gap-1 rounded-full bg-accent-500/30 px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wider text-accent-200">
          ● Career Sprint 2028
        </span>
        Deterministic SQL eligibility, evidence-grounded shortlisting, and Onee AI voice assistant.
      </div>
      <header className="sticky top-0 z-40 border-b border-line/80 bg-white/80 backdrop-blur-xl transition-colors dark:border-line-dark/80 dark:bg-[#191320]/80">
        <div className="mx-auto flex h-16 max-w-[1320px] items-center justify-between gap-3 px-4 sm:px-6 lg:px-8">
          {/* Brand: Official AntBox logo.webp */}
          <NavLink to="/" className="flex shrink-0 items-center gap-2.5">
            <img
              src="/branding/logo.webp"
              alt="AntBox"
              className="h-7 w-auto object-contain transition-transform duration-200 hover:scale-[1.03] dark:brightness-0 dark:invert"
            />
            <span className="sr-only">ANTBOX</span>
            <span className="hidden border-l border-line pl-2.5 text-[11px] font-medium text-ink-secondary sm:block dark:border-line-dark dark:text-slate-400">
              AI-powered recruitment intelligence
            </span>
          </NavLink>

          {/* Strict 2-item primary navigation with smooth sliding segmented pill */}
          <nav
            ref={navRef}
            aria-label="Primary navigation"
            className="relative flex items-center gap-1 rounded-full border border-line bg-surface-muted p-1 dark:border-line-dark dark:bg-surface-dark-muted"
          >
            {pillStyle.ready && (
              <span
                aria-hidden="true"
                className="pointer-events-none absolute top-1 bottom-1 left-0 rounded-full bg-white shadow-pill transition-all duration-300 ease-[cubic-bezier(0.22,1,0.36,1)] dark:bg-surface-dark"
                style={{
                  width: pillStyle.width,
                  transform: `translate3d(${pillStyle.left}px, 0, 0)`,
                }}
              />
            )}
            {PRIMARY_NAV.map(({ to, label, end, Icon }, idx) => (
              <NavLink
                key={to}
                ref={(el) => {
                  linkRefs.current[idx] = el;
                }}
                to={to}
                end={end}
                className={({ isActive }) =>
                  `btn-press relative z-10 inline-flex items-center gap-1.5 whitespace-nowrap rounded-full px-3.5 py-1.5 text-xs font-medium transition-colors duration-200 sm:px-4 ${
                    isActive
                      ? pillStyle.ready
                        ? 'text-ink dark:text-white'
                        : 'bg-white text-ink shadow-pill dark:bg-surface-dark dark:text-white'
                      : 'text-ink-secondary hover:text-ink dark:text-slate-400 dark:hover:text-white'
                  }`
                }
              >
                <Icon className="h-3.5 w-3.5" aria-hidden="true" />
                <span>{label}</span>
              </NavLink>
            ))}
          </nav>

          {/* Standalone utility controls: Guided Tour + Theme toggle (zero sign-in wall) */}
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setTourOpen(true)}
              aria-label="Take guided tour"
              className="btn-press inline-flex h-9 items-center gap-1.5 rounded-full border border-line bg-white px-3.5 text-xs font-medium text-ink shadow-pill hover:border-accent-400 hover:text-accent-600 dark:border-line-dark dark:bg-surface-dark dark:text-slate-200 dark:hover:text-accent-300"
            >
              <Compass className="h-3.5 w-3.5 text-accent-500" />
              <span className="hidden sm:inline">Take Tour</span>
            </button>

            <button
              type="button"
              onClick={toggleTheme}
              aria-label={dark ? 'Switch to light theme' : 'Switch to dark theme'}
              title={dark ? 'Light theme' : 'Dark theme'}
              className="btn-press inline-flex h-9 w-9 items-center justify-center rounded-full border border-line bg-white text-ink-secondary shadow-pill hover:text-ink dark:border-line-dark dark:bg-surface-dark dark:text-slate-300"
            >
              {dark ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
            </button>
          </div>
        </div>
      </header>

      {dashQuery.data?.synthetic_demo && (
        <div className="border-b border-warning/30 bg-warning-soft px-4 py-2 text-xs font-medium text-warning dark:border-amber-900 dark:bg-amber-950/60 dark:text-amber-200">
          <div className="mx-auto flex max-w-[1320px] items-center gap-2 px-2">
            <ShieldAlert className="h-4 w-4 shrink-0" />
            <span>Demo mode: all candidates, resumes, and messages are synthetic sample data.</span>
          </div>
        </div>
      )}

      <main className="mx-auto max-w-[1320px] px-4 py-6 sm:px-6 lg:px-8">{children}</main>

      <ProductTour open={tourOpen} onClose={closeTour} />
    </div>
  );
}

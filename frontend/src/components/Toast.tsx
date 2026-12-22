/*
 * Toast.tsx
 * Lightweight context provider for transient top/bottom status notifications
 * (shortlist generated, review decision recorded, eval re-run complete, or errors).
 */
import { createContext, useCallback, useContext, useState, type ReactNode } from 'react';
import { AlertCircle, AlertTriangle, CheckCircle2, Info, X } from 'lucide-react';

export type ToastTone = 'success' | 'warning' | 'error' | 'info';

interface ToastItem {
  id: number;
  tone: ToastTone;
  message: string;
}

interface ToastContextValue {
  pushToast: (message: string, tone?: ToastTone) => void;
}

const ToastContext = createContext<ToastContextValue>({
  pushToast: () => undefined,
});

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([]);

  const dismiss = useCallback((id: number) => {
    setItems((prev) => prev.filter((item) => item.id !== id));
  }, []);

  const pushToast = useCallback(
    (message: string, tone: ToastTone = 'info') => {
      const id = Date.now() + Math.floor(Math.random() * 1000);
      setItems((prev) => [...prev.slice(-3), { id, tone, message }]);
      window.setTimeout(() => dismiss(id), 4500);
    },
    [dismiss]
  );

  return (
    <ToastContext.Provider value={{ pushToast }}>
      {children}
      <div
        aria-live="polite"
        aria-label="Notifications"
        className="pointer-events-none fixed bottom-4 right-4 z-[60] flex w-full max-w-sm flex-col gap-2 px-4 sm:px-0"
      >
        {items.map((item) => {
          const styles: Record<ToastTone, string> = {
            success:
              'border-success/30 bg-white text-ink dark:border-emerald-800 dark:bg-surface-dark dark:text-emerald-200',
            warning:
              'border-warning/35 bg-white text-ink dark:border-amber-800 dark:bg-surface-dark dark:text-amber-200',
            error:
              'border-danger/30 bg-white text-ink dark:border-rose-800 dark:bg-surface-dark dark:text-rose-200',
            info: 'border-line bg-white text-ink dark:border-line-dark dark:bg-surface-dark dark:text-slate-100',
          };
          const Icon =
            item.tone === 'success'
              ? CheckCircle2
              : item.tone === 'warning'
                ? AlertTriangle
                : item.tone === 'error'
                  ? AlertCircle
                  : Info;
          const iconColor =
            item.tone === 'success'
              ? 'text-success dark:text-emerald-400'
              : item.tone === 'warning'
                ? 'text-warning dark:text-amber-400'
                : item.tone === 'error'
                  ? 'text-danger dark:text-rose-400'
                  : 'text-accent-500';
          return (
            <div
              key={item.id}
              role="status"
              className={`animate-toast-in pointer-events-auto flex items-start gap-2.5 rounded-2xl border px-4 py-3 text-xs font-medium shadow-card-hover backdrop-blur-md ${styles[item.tone]}`}
            >
              <Icon className={`mt-0.5 h-4 w-4 shrink-0 ${iconColor}`} />
              <p className="flex-1 leading-relaxed">{item.message}</p>
              <button
                type="button"
                onClick={() => dismiss(item.id)}
                aria-label="Dismiss notification"
                className="rounded-full p-0.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700 dark:hover:bg-slate-800"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          );
        })}
      </div>
    </ToastContext.Provider>
  );
}

// eslint-disable-next-line react-refresh/only-export-components
export function useToast(): ToastContextValue {
  return useContext(ToastContext);
}

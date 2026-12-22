/*
 * OneeAvatarStage.tsx
 * Renders the live Onee interactive companion inside the unified AI Assistant dock.
 *
 * Responsibilities:
 *   - Loads the vendored OneeAvatarWeb bundle and character JSON from `/vendor/`.
 *   - Maps live assistant states (idle, greeting, listening, thinking, streaming,
 *     speaking, error) to avatar animations and subtle violet/green/danger halos.
 *   - Exposes the single unified microphone CTA (`Talk to Onee`, live timer while
 *     recording, or `Interrupt & Speak` during TTS playback) above the composer slot.
 */
import { useEffect, useRef, useState, type ReactNode } from 'react';
import { Bot, Mic, MicOff, Sparkles, Square } from 'lucide-react';
import { Badge } from './ui';

export type OneeCompanionMood =
  | 'idle'
  | 'greeting'
  | 'listening'
  | 'thinking'
  | 'streaming'
  | 'speaking'
  | 'error';

interface OneeAvatarInstance {
  setState?: (state: string) => void;
  setMuted?: (muted: boolean) => void;
  poke?: (gesture: string) => void;
  destroy?: () => void;
}

interface OneeAvatarGlobal {
  createAvatar?: (
    container: HTMLElement,
    options: Record<string, unknown>
  ) => OneeAvatarInstance;
}

const STATE_META: Record<
  OneeCompanionMood,
  { anim: string; label: string; sub: string; tone: 'neutral' | 'success' | 'warning' | 'accent' | 'danger' }
> = {
  idle: {
    anim: 'idle',
    label: 'Ready',
    sub: 'Tap Onee or the mic to talk',
    tone: 'neutral',
  },
  greeting: {
    anim: 'happy',
    label: 'Welcome',
    sub: 'Ready to help with AntBox',
    tone: 'accent',
  },
  listening: {
    anim: 'listening',
    label: 'Listening',
    sub: 'Listening… auto-sends on pause',
    tone: 'danger',
  },
  thinking: {
    anim: 'thinking',
    label: 'Thinking',
    sub: 'Querying verified DuckDB records…',
    tone: 'accent',
  },
  streaming: {
    anim: 'working',
    label: 'Responding',
    sub: 'Streaming evidence-backed reply…',
    tone: 'accent',
  },
  speaking: {
    anim: 'happy',
    label: 'Speaking',
    sub: 'Speaking via Groq Orpheus (tap mic to interrupt)',
    tone: 'success',
  },
  error: {
    anim: 'sad',
    label: 'Attention',
    sub: 'Check connection or retry',
    tone: 'warning',
  },
};

function sanitizeAvatarDef(data: unknown): unknown {
  try {
    const clone = JSON.parse(JSON.stringify(data));
    if (clone?.body?.primary) {
      for (const k of ['morphRoundness', 'tipRoundness', 'baseRoundness']) {
        if (typeof clone.body.primary[k] === 'number') {
          clone.body.primary[k] = Math.min(1, Math.max(0, clone.body.primary[k]));
        }
      }
    }
    return clone;
  } catch {
    return data;
  }
}

export function OneeAvatarStage({
  mood,
  statusText,
  isListening,
  isSpeaking,
  voiceReady,
  focused = false,
  disabled = false,
  onMicClick,
  onPokeGreet,
  children,
}: {
  mood: OneeCompanionMood;
  statusText?: string | null;
  isListening: boolean;
  isSpeaking: boolean;
  voiceReady: boolean;
  focused?: boolean;
  disabled?: boolean;
  onMicClick: () => void;
  onPokeGreet?: () => void;
  children?: ReactNode;
}) {
  const mountRef = useRef<HTMLDivElement | null>(null);
  const stageRef = useRef<HTMLDivElement | null>(null);
  const avatarRef = useRef<OneeAvatarInstance | null>(null);
  const activeAnimRef = useRef<string>('idle');
  const [avatarLoaded, setAvatarLoaded] = useState(false);
  const [listenSeconds, setListenSeconds] = useState(0);

  // Track live recording duration so the single Onee mic button gives clear feedback.
  useEffect(() => {
    if (!isListening) {
      setListenSeconds(0);
      return;
    }
    const start = Date.now();
    const timer = window.setInterval(() => {
      setListenSeconds(Math.floor((Date.now() - start) / 1000));
    }, 250);
    return () => window.clearInterval(timer);
  }, [isListening]);

  const listenClock = `${Math.floor(listenSeconds / 60)}:${String(listenSeconds % 60).padStart(2, '0')}`;

  const meta = STATE_META[mood] ?? STATE_META.idle;

  // Mount OneeAvatarWeb runtime from /vendor/onee.avatar.json
  useEffect(() => {
    let cancelled = false;

    async function init() {
      const mount = mountRef.current;
      const runtime = (window as unknown as { OneeAvatarWeb?: OneeAvatarGlobal }).OneeAvatarWeb;
      if (!mount || !runtime?.createAvatar) return;

      try {
        const resp = await fetch('/vendor/onee.avatar.json');
        if (!resp.ok || cancelled) return;
        const raw = await resp.json();
        if (cancelled || !mountRef.current) return;
        const def = sanitizeAvatarDef(raw);
        mountRef.current.innerHTML = '';
        const inst = runtime.createAvatar(mountRef.current, {
          character: def,
          state: 'idle',
          followPointer: true,
          settleAfterMs: 0,
          size: '100%',
          ariaLabel: 'Onee interactive AntBox recruitment companion',
        });
        avatarRef.current = inst;
        activeAnimRef.current = 'idle';
        setAvatarLoaded(true);
      } catch {
        // Fallback icon remains visible cleanly.
      }
    }

    // Retry briefly if defer script is still initializing
    const runtime = (window as unknown as { OneeAvatarWeb?: OneeAvatarGlobal }).OneeAvatarWeb;
    if (runtime?.createAvatar) {
      void init();
    } else {
      const timer = setTimeout(() => void init(), 250);
      return () => {
        cancelled = true;
        clearTimeout(timer);
      };
    }

    return () => {
      cancelled = true;
      try {
        avatarRef.current?.destroy?.();
      } catch {
        // ignore
      }
      avatarRef.current = null;
    };
  }, []);

  // Sync Onee expression & poke animations with live assistant mood
  useEffect(() => {
    const inst = avatarRef.current;
    if (!inst) return;
    try {
      if (activeAnimRef.current !== meta.anim && typeof inst.setState === 'function') {
        inst.setState(meta.anim);
        activeAnimRef.current = meta.anim;
      }
      if (typeof inst.poke === 'function') {
        if (mood === 'greeting') inst.poke('bounce');
        else if (mood === 'speaking') inst.poke('nod');
      }
    } catch {
      // ignore
    }
  }, [mood, meta.anim]);

  // Smooth multi-harmonic vocal cadence ring pulse while speaking
  useEffect(() => {
    const stage = stageRef.current;
    if (!stage) return;
    if (!isSpeaking) {
      stage.style.setProperty('--onee-amp', '0');
      return;
    }

    let rafId = 0;
    let lastNod = performance.now();
    const tick = (now: number) => {
      const t = now * 0.008;
      const env = 0.35 + 0.35 * Math.abs(Math.sin(t)) + 0.2 * Math.abs(Math.sin(t * 2.3 + 0.7));
      stage.style.setProperty('--onee-amp', Math.min(1, env).toFixed(3));
      if (now - lastNod > 1800 && avatarRef.current?.poke) {
        lastNod = now;
        try {
          avatarRef.current.poke('nod');
        } catch {
          // ignore
        }
      }
      rafId = requestAnimationFrame(tick);
    };
    rafId = requestAnimationFrame(tick);
    return () => {
      cancelAnimationFrame(rafId);
      stage.style.setProperty('--onee-amp', '0');
    };
  }, [isSpeaking]);

  const handleStageClick = () => {
    try {
      avatarRef.current?.poke?.('bounce');
    } catch {
      // ignore
    }
    onPokeGreet?.();
  };

  return (
    <div
      className={`onee-companion-card focus-card-transition relative overflow-hidden rounded-2xl border bg-white/90 p-4 backdrop-blur-md dark:bg-surface-dark/90 ${
        isListening
          ? 'border-danger/60 shadow-[0_0_0_3px_rgba(225,29,72,0.14),0_14px_34px_-12px_rgba(225,29,72,0.3)]'
          : focused
            ? 'focus-aura-pulse border-accent-400/85 shadow-[0_0_0_3px_rgba(147,51,234,0.16),0_14px_36px_-12px_rgba(147,51,234,0.34)]'
            : 'border-line shadow-card hover:shadow-card-hover dark:border-line-dark'
      }`}
    >
      <div className="flex flex-col items-center gap-4 sm:flex-row sm:justify-between">
        <div className="flex items-center gap-4">
          {/* Interactive Onee Stage */}
          <button
            type="button"
            onClick={handleStageClick}
            title="Click Onee to wave or greet"
            aria-label="Interact with Onee avatar"
            className="group relative shrink-0 rounded-full focus:outline-none focus-visible:ring-2 focus-visible:ring-accent-500"
          >
            <div
              ref={stageRef}
              data-state={mood}
              className={`onee-avatar-stage relative flex h-16 w-16 items-center justify-center overflow-hidden rounded-full border-2 bg-gradient-to-br from-accent-50 via-white to-accent-100/60 transition-all duration-300 dark:from-accent-700/25 dark:via-surface-dark dark:to-surface-dark-muted ${
                isListening
                  ? 'border-danger shadow-[0_0_24px_rgba(225,29,72,0.28)]'
                  : isSpeaking
                    ? 'border-success shadow-[0_0_24px_rgba(16,185,129,0.28)]'
                    : mood === 'thinking' || mood === 'streaming'
                      ? 'border-accent-500 shadow-[0_0_24px_rgba(147,51,234,0.26)]'
                      : 'border-line group-hover:border-accent-400 dark:border-line-dark'
              }`}
            >
              <div ref={mountRef} className="h-full w-full" />
              {!avatarLoaded && (
                <div className="pointer-events-none absolute inset-0 flex items-center justify-center">
                  <Bot className="h-9 w-9 text-accent-500 transition-transform duration-300 group-hover:scale-110" />
                </div>
              )}
            </div>
            {(isListening || isSpeaking) && (
              <span
                aria-hidden="true"
                className={`pointer-events-none absolute -inset-1 rounded-full border-2 opacity-60 animate-ping ${
                  isListening ? 'border-danger/50' : 'border-success/50'
                }`}
              />
            )}
          </button>

          {/* Live Status & Caption */}
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-sm font-semibold tracking-tight text-ink dark:text-white">
                Onee · AntBox Companion
              </h2>
              <Badge tone={meta.tone}>{meta.label}</Badge>
              {voiceReady && (
                <Badge tone="success">
                  <Sparkles className="mr-1 h-3 w-3" />
                  Groq Voice
                </Badge>
              )}
            </div>
            <p className="mt-1 text-xs text-ink-secondary dark:text-slate-400">
              {statusText || meta.sub}
            </p>
          </div>
        </div>

        {/* Single unified Voice CTA inside Onee Companion (idle / listening / speaking interrupt) */}
        <button
          type="button"
          onClick={onMicClick}
          disabled={disabled && !isListening && !isSpeaking}
          aria-pressed={isListening}
          aria-label={
            isListening
              ? 'Stop voice recording and send'
              : isSpeaking
                ? 'Interrupt Onee and speak'
                : 'Talk to Onee using microphone'
          }
          className={`btn-press inline-flex shrink-0 items-center gap-2 rounded-full px-4 py-2 text-xs font-semibold shadow-sm transition-all disabled:cursor-not-allowed disabled:opacity-50 ${
            isListening
              ? 'bg-danger text-white shadow-[0_6px_18px_rgba(225,29,72,0.3)]'
              : isSpeaking
                ? 'bg-success text-white shadow-[0_6px_18px_rgba(16,185,129,0.28)]'
                : 'bg-accent-500 text-white hover:bg-accent-600 shadow-[0_6px_18px_rgba(147,51,234,0.32)]'
          }`}
        >
          {isListening ? (
            <>
              <span className="h-2 w-2 rounded-full bg-white animate-pulse" aria-hidden="true" />
              <MicOff className="h-3.5 w-3.5" />
              <span>Stop & Send</span>
              <span className="font-mono text-[11px] tabular-nums opacity-90">{listenClock}</span>
            </>
          ) : isSpeaking ? (
            <>
              <Square className="h-3 w-3 fill-current" />
              <span>Interrupt & Speak</span>
            </>
          ) : (
            <>
              <Mic className="h-3.5 w-3.5" />
              <span>Talk to Onee</span>
            </>
          )}
        </button>
      </div>
      {children && (
        <div className="mt-3.5 border-t border-line pt-3 dark:border-line-dark">{children}</div>
      )}
    </div>
  );
}

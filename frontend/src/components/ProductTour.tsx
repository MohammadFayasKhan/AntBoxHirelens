/*
 * Dynamic Cross-Page Spotlight Product Tour for AntBox Recruitment Intelligence.
 *
 * Walks smoothly across BOTH pages (`/` Dashboard and `/assistant` AI Assistant):
 *   - Uses a sharp box-shadow cutout spotlight ring (NO full-screen backdrop blur)
 *     so the highlighted component stays 100% razor sharp while everything outside
 *     dims gently.
 *   - Automatically switches routes with react-router when moving between Dashboard
 *     and AI Assistant steps, polls briefly for the target element to mount, and
 *     glides to each card using damped easeOutQuint scrolling.
 *   - Automatically measures the popover's real rendered height so the header,
 *     explanation, and navigation controls never clip off any viewport edge.
 */

import { useCallback, useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { ArrowLeft, ArrowRight, Compass, Sparkles, X } from 'lucide-react';
import { Badge } from './ui';
import { smoothScrollWindowToElement } from '../utils/smoothMotion';

export const TOUR_STORAGE_KEY = 'antbox_tour_seen_v1';

interface TourStep {
  route: '/' | '/assistant';
  pageLabel: string;
  title: string;
  tag: string;
  selector: string;
  fallbackSelector?: string;
  plainEnglish: string;
  whyItMatters: string;
  nextLabel?: string;
}

const TOUR_STEPS: TourStep[] = [
  // ---- Dashboard Page (/) ----
  {
    route: '/',
    pageLabel: 'Dashboard',
    title: 'Recruitment Overview',
    tag: 'Overview',
    selector: '#section-overview-block',
    fallbackSelector: '#section-overview',
    plainEnglish:
      'These four tiles summarize the live cohort in DuckDB: total registered candidates, parsed resumes, profiles ready for screening, and profiles held for human review.',
    whyItMatters:
      'Every number comes directly from real local tables. Nothing is guessed or fabricated.',
  },
  {
    route: '/',
    pageLabel: 'Dashboard',
    title: 'Interactive Auto-Playing Pipeline',
    tag: 'Live Flow',
    selector: '#section-pipeline-flow',
    plainEnglish:
      'Watch the signal travel through all 5 AntBox stages automatically, or click any stage to pause and inspect whether it uses deterministic code or optional AI.',
    whyItMatters:
      'Running hard checks in code saves LLM cost and eliminates hallucinated eligibility.',
  },
  {
    route: '/',
    pageLabel: 'Dashboard',
    title: 'Requirement & Ranked Shortlist Studio',
    tag: 'Core Screening',
    selector: '#section-requirement-shortlist',
    plainEnglish:
      'The left card holds hard SQL gates, live run counts, and score weights. The right card displays the top 10 ranked candidates with expandable score bars and exact resume quotes.',
    whyItMatters:
      'Both cards share equal height and scroll independently so criteria and proof stay side-by-side.',
  },
  {
    route: '/',
    pageLabel: 'Dashboard',
    title: 'Candidate Verification & Human Review',
    tag: 'Safety First',
    selector: '#section-candidate-verification',
    plainEnglish:
      'If a resume is blank, has a CGPA mismatch, or contains another student’s contact info, AntBox flags it here and holds it out of automatic shortlists for human inspection.',
    whyItMatters:
      'AI confidence alone never approves a risky profile. Every decision is append-only.',
  },
  {
    route: '/',
    pageLabel: 'Dashboard',
    title: 'Inbox Operations & Privacy Guard',
    tag: 'Safe Triage',
    selector: '#section-inbox',
    plainEnglish:
      'Incoming student and college emails/WhatsApp messages are sorted automatically. Sensitive topics (stipend, offers, complaints, medical, other students) stay human-only.',
    whyItMatters:
      'AntBox never promises jobs, never confirms unverified dates, and never auto-sends replies.',
  },
  {
    route: '/',
    pageLabel: 'Dashboard',
    title: 'Evaluation & Release Health Gate',
    tag: 'Proof & Quality',
    selector: '#section-evaluation',
    plainEnglish:
      'Automated checks measure zero eligibility violations, 100% grounded citations, prompt-injection resistance, inbox precision/recall, latency, cost, and 60 extra adversarial tests.',
    whyItMatters:
      'Getting a demo to work once is easy. Automated release gates prove it stays reliable.',
  },
  {
    route: '/',
    pageLabel: 'Dashboard',
    title: 'Meet Onee, Your AI Assistant',
    tag: 'Next Page',
    selector: 'a[href="/assistant"]',
    plainEnglish:
      'Next, we will step into the AI Assistant page where you can chat or speak directly with Onee to query live shortlists, inspect discrepancies, and verify citations.',
    whyItMatters:
      'Consequential actions (like running a shortlist) always require explicit human confirmation.',
    nextLabel: 'Tour AI Assistant',
  },

  // ---- AI Assistant Page (/assistant) ----
  {
    route: '/assistant',
    pageLabel: 'AI Assistant',
    title: 'AI Assistant Context & Scope',
    tag: 'Context',
    selector: '#tour-assistant-header',
    plainEnglish:
      'Use the Context selector on the right to let Onee auto-detect requirements from your prompt, or lock conversations to a specific role such as REQ-01 or REQ-02.',
    whyItMatters:
      'Locking context prevents cross-role confusion when comparing candidates or checking eligibility rules.',
  },
  {
    route: '/assistant',
    pageLabel: 'AI Assistant',
    title: 'Chat History & Voice Settings',
    tag: 'Controls',
    selector: '#tour-assistant-toolbar',
    plainEnglish:
      'Browse or resume previous conversations, start a fresh thread, toggle Auto-speak On/Off, or choose your preferred Groq Orpheus voice.',
    whyItMatters:
      'Every conversation persists locally in your browser so you can revisit evidence without re-querying.',
  },
  {
    route: '/assistant',
    pageLabel: 'AI Assistant',
    title: 'Grounded Conversation Stream',
    tag: 'Verified Chat',
    selector: '#tour-assistant-feed',
    plainEnglish:
      'Watch Onee think through real DuckDB tool calls and stream structured answers (Result, Why, Evidence, Rule, and Next Action) with clickable citations and tool traces.',
    whyItMatters:
      'Every claim is backed by backend records, and sensitive actions always show a Confirm & execute button first.',
  },
  {
    route: '/assistant',
    pageLabel: 'AI Assistant',
    title: 'Onee Companion & Voice Button',
    tag: 'Voice + Avatar',
    selector: '#tour-onee-stage',
    plainEnglish:
      'Onee reacts live to listening, thinking, responding, and speaking states. Use the single Talk to Onee button for Groq Whisper speech-to-text, live duration tracking, or interrupting playback.',
    whyItMatters:
      'Focus smoothly glides up to the chat stream while answering, then back down to Onee once streaming completes.',
  },
  {
    route: '/assistant',
    pageLabel: 'AI Assistant',
    title: 'Smart Composer & Prompt Chips',
    tag: 'Smart Prompts',
    selector: '#tour-assistant-composer',
    plainEnglish:
      'Type any question in plain English or click a minimal prompt chip below the bar. Chips update dynamically after every answer to suggest relevant follow-ups.',
    whyItMatters:
      'Even non-technical reviewers can explore candidates, discrepancies, and release gates in one click.',
  },
];

const FIRST_ASSISTANT_STEP_IDX = TOUR_STEPS.findIndex((s) => s.route === '/assistant');

interface TargetBox {
  top: number;
  left: number;
  width: number;
  height: number;
}

export function ProductTour({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}) {
  // Mount the inner tour fresh on each open so initial step matches the active page synchronously.
  if (!open) return null;
  return <ProductTourActive onClose={onClose} />;
}

function ProductTourActive({ onClose }: { onClose: () => void }) {
  const location = useLocation();
  const navigate = useNavigate();
  const [stepIdx, setStepIdx] = useState(() =>
    location.pathname.startsWith('/assistant') && FIRST_ASSISTANT_STEP_IDX >= 0
      ? FIRST_ASSISTANT_STEP_IDX
      : 0
  );
  const [targetBox, setTargetBox] = useState<TargetBox | null>(null);
  const [cardHeight, setCardHeight] = useState(300);
  const cardRef = useRef<HTMLDivElement | null>(null);

  // Publish active tour state so page-level arrival scroll choreography defers cleanly.
  useEffect(() => {
    document.documentElement.dataset.tourOpen = 'true';
    return () => {
      document.documentElement.dataset.tourOpen = '';
    };
  }, []);

  const findStepNode = useCallback((idx: number): HTMLElement | null => {
    const step = TOUR_STEPS[idx];
    if (!step) return null;
    const node =
      document.querySelector(step.selector) ||
      (step.fallbackSelector ? document.querySelector(step.fallbackSelector) : null);
    return node instanceof HTMLElement ? node : null;
  }, []);

  const measureTarget = useCallback(
    (idx: number) => {
      const node = findStepNode(idx);
      if (!node) {
        setTargetBox(null);
        return;
      }
      const rect = node.getBoundingClientRect();
      const pad = 8;
      const top = Math.max(8, rect.top - pad);
      const left = Math.max(8, rect.left - pad);
      setTargetBox({
        top,
        left,
        width: Math.min(window.innerWidth - left - 8, rect.width + pad * 2),
        height: Math.min(window.innerHeight - top - 8, rect.height + pad * 2),
      });
    },
    [findStepNode]
  );

  // Navigate automatically when moving between Dashboard and AI Assistant tour steps,
  // then smoothly glide the viewport to the target card once it finishes mounting.
  useEffect(() => {
    const step = TOUR_STEPS[stepIdx];
    if (!step) return;

    const currentMatches =
      step.route === '/'
        ? location.pathname === '/'
        : location.pathname.startsWith(step.route);

    if (!currentMatches) {
      setTargetBox(null);
      navigate(step.route);
    }

    let cancelled = false;
    let attempts = 0;
    let pollTimer = 0;
    let raf = 0;
    const followTimers: number[] = [];

    const update = () => {
      cancelAnimationFrame(raf);
      raf = requestAnimationFrame(() => {
        if (cancelled) return;
        measureTarget(stepIdx);
        if (cardRef.current) {
          setCardHeight(cardRef.current.offsetHeight || 300);
        }
      });
    };

    const lockOntoTarget = () => {
      if (cancelled) return;
      const node = findStepNode(stepIdx);
      if (!node) {
        if (attempts < 24) {
          attempts += 1;
          pollTimer = window.setTimeout(lockOntoTarget, 60);
        }
        return;
      }

      // Immediately spotlight, glide smoothly to the card, and re-measure during settle.
      update();
      smoothScrollWindowToElement(node, {
        block: 'center',
        duration: 620,
        topOffset: 84,
        bottomMargin: 28,
      });
      followTimers.push(window.setTimeout(update, 180));
      followTimers.push(window.setTimeout(update, 420));
      followTimers.push(window.setTimeout(update, 680));
    };

    pollTimer = window.setTimeout(lockOntoTarget, currentMatches ? 40 : 120);

    window.addEventListener('scroll', update, { passive: true });
    window.addEventListener('resize', update);
    return () => {
      cancelled = true;
      window.clearTimeout(pollTimer);
      followTimers.forEach((id) => window.clearTimeout(id));
      cancelAnimationFrame(raf);
      window.removeEventListener('scroll', update);
      window.removeEventListener('resize', update);
    };
  }, [stepIdx, location.pathname, navigate, findStepNode, measureTarget]);

  const goToStep = useCallback((nextIdx: number) => {
    const clamped = Math.max(0, Math.min(TOUR_STEPS.length - 1, nextIdx));
    setStepIdx(clamped);
  }, []);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
      if (e.key === 'ArrowRight') goToStep(stepIdx + 1);
      if (e.key === 'ArrowLeft') goToStep(stepIdx - 1);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [stepIdx, goToStep, onClose]);

  const step = TOUR_STEPS[stepIdx];
  const isFirst = stepIdx === 0;
  const isLast = stepIdx === TOUR_STEPS.length - 1;
  const progressPct = Math.round(((stepIdx + 1) / TOUR_STEPS.length) * 100);

  // Measure real viewport and keep the entire popover (including buttons) strictly inside bounds.
  const vw = typeof window !== 'undefined' ? window.innerWidth : 1280;
  const vh = typeof window !== 'undefined' ? window.innerHeight : 800;
  const margin = 16;
  const gap = 16;
  const cardWidth = Math.min(436, vw - margin * 2);

  let popoverTop = Math.max(margin, (vh - cardHeight) / 2);
  let arrowDir: 'up' | 'down' | 'none' = 'none';

  if (targetBox) {
    const spaceBelow = vh - (targetBox.top + targetBox.height) - margin;
    const spaceAbove = targetBox.top - margin;

    if (spaceBelow >= cardHeight + gap) {
      popoverTop = targetBox.top + targetBox.height + gap;
      arrowDir = 'up';
    } else if (spaceAbove >= cardHeight + gap) {
      popoverTop = targetBox.top - cardHeight - gap;
      arrowDir = 'down';
    } else {
      // Very tall target: dock cleanly near the bottom of the viewport with full visibility.
      popoverTop = Math.max(margin, vh - cardHeight - margin);
      arrowDir = 'none';
    }
  }

  const popoverLeft = targetBox
    ? Math.max(
        margin,
        Math.min(vw - cardWidth - margin, targetBox.left + targetBox.width / 2 - cardWidth / 2)
      )
    : Math.max(margin, (vw - cardWidth) / 2);
  const arrowLeft = targetBox
    ? Math.max(24, Math.min(cardWidth - 24, targetBox.left + targetBox.width / 2 - popoverLeft))
    : cardWidth / 2;

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Guided tour of AntBox"
      className="fixed inset-0 z-[70]"
    >
      {/* Click-catcher over the viewport (NO blur so spotlighted content stays razor sharp) */}
      <div
        className={`fixed inset-0 ${targetBox ? 'bg-transparent' : 'bg-[#120d17]/55'}`}
        onClick={onClose}
      />

      {/* Sharp spotlight cutout ring: massive outer shadow dims everything OUTSIDE the target */}
      {targetBox && (
        <div
          aria-hidden="true"
          className="pointer-events-none fixed z-[71] rounded-2xl border-2 border-accent-500 transition-all duration-500 ease-[cubic-bezier(0.22,1,0.36,1)]"
          style={{
            top: targetBox.top,
            left: targetBox.left,
            width: targetBox.width,
            height: targetBox.height,
            boxShadow:
              '0 0 0 9999px rgba(18, 13, 23, 0.52), 0 0 0 4px rgba(147, 51, 234, 0.28), 0 0 28px rgba(147, 51, 234, 0.35)',
          }}
        />
      )}

      {/* Floating explanation card strictly clamped inside the viewport */}
      <div
        ref={cardRef}
        className="animate-modal-in fixed z-[72] max-h-[calc(100vh-32px)] overflow-y-auto rounded-3xl border border-line bg-white shadow-2xl transition-all duration-500 ease-[cubic-bezier(0.22,1,0.36,1)] dark:border-line-dark dark:bg-surface-dark"
        style={{
          top: popoverTop,
          left: popoverLeft,
          width: cardWidth,
        }}
      >
        {arrowDir !== 'none' && (
          <span
            aria-hidden="true"
            className={`absolute h-3.5 w-3.5 rotate-45 border-line bg-white dark:border-line-dark dark:bg-surface-dark ${
              arrowDir === 'up' ? '-top-2 border-l border-t' : '-bottom-2 border-b border-r'
            }`}
            style={{ left: arrowLeft - 7 }}
          />
        )}

        {/* Animated progress ribbon */}
        <div className="h-1.5 w-full overflow-hidden rounded-t-3xl bg-surface-muted dark:bg-surface-dark-muted">
          <div
            className="h-full bg-gradient-to-r from-accent-400 to-accent-600 transition-all duration-500 ease-[cubic-bezier(0.22,1,0.36,1)]"
            style={{ width: `${progressPct}%` }}
          />
        </div>

        <div className="space-y-3.5 p-5">
          <div className="flex items-start justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              <span className="inline-flex h-7 w-7 items-center justify-center rounded-xl bg-accent-50 text-accent-600 dark:bg-accent-700/30 dark:text-accent-200">
                <Compass className="h-4 w-4" />
              </span>
              <Badge tone="neutral">{step.pageLabel}</Badge>
              <Badge tone="accent">{step.tag}</Badge>
              <span className="font-mono text-[11px] text-ink-secondary dark:text-slate-400">
                {stepIdx + 1}/{TOUR_STEPS.length}
              </span>
            </div>
            <button
              type="button"
              onClick={onClose}
              aria-label="Close tour"
              className="rounded-full p-1 text-ink-secondary hover:bg-surface-muted hover:text-ink dark:hover:bg-surface-dark-muted"
            >
              <X className="h-4 w-4" />
            </button>
          </div>

          <div key={stepIdx} className="animate-panel-open space-y-2.5">
            <h3 className="text-base font-semibold tracking-tight text-ink dark:text-white">
              {step.title}
            </h3>
            <p className="text-xs leading-relaxed text-ink-secondary dark:text-slate-300">
              {step.plainEnglish}
            </p>
            <div className="rounded-2xl border border-accent-200/80 bg-accent-50/80 p-3 text-[11px] text-ink dark:border-accent-700/40 dark:bg-accent-700/20 dark:text-slate-200">
              <p className="flex items-center gap-1.5 font-semibold text-accent-700 dark:text-accent-300">
                <Sparkles className="h-3.5 w-3.5" />
                Why this matters
              </p>
              <p className="mt-0.5 leading-relaxed">{step.whyItMatters}</p>
            </div>
          </div>

          {/* Clickable cross-page step dots grouped subtly with a divider between Dashboard & AI Assistant */}
          <div className="flex items-center justify-center gap-1.5">
            {TOUR_STEPS.map((s, idx) => (
              <div key={s.selector + idx} className="flex items-center gap-1.5">
                {idx === FIRST_ASSISTANT_STEP_IDX && (
                  <span
                    aria-hidden="true"
                    className="mx-0.5 h-3 w-px bg-line dark:bg-slate-600"
                  />
                )}
                <button
                  type="button"
                  title={`${s.pageLabel}: ${s.title}`}
                  aria-label={`Go to step ${idx + 1}: ${s.title}`}
                  onClick={() => goToStep(idx)}
                  className={`h-1.5 rounded-full transition-all duration-300 ${
                    idx === stepIdx
                      ? 'w-5 bg-accent-500'
                      : 'w-1.5 bg-line hover:bg-accent-300 dark:bg-slate-600'
                  }`}
                />
              </div>
            ))}
          </div>

          <div className="flex items-center justify-between gap-2 border-t border-line pt-3 dark:border-line-dark">
            <button
              type="button"
              onClick={onClose}
              className="text-xs font-medium text-ink-secondary hover:text-ink dark:text-slate-400 dark:hover:text-white"
            >
              Skip tour
            </button>
            <div className="flex items-center gap-2">
              {!isFirst && (
                <button
                  type="button"
                  onClick={() => goToStep(stepIdx - 1)}
                  className="btn-press inline-flex items-center gap-1 rounded-full border border-line bg-white px-3 py-1.5 text-xs font-medium text-ink dark:border-line-dark dark:bg-surface-dark dark:text-slate-200"
                >
                  <ArrowLeft className="h-3.5 w-3.5" />
                  Back
                </button>
              )}
              <button
                type="button"
                onClick={() => {
                  if (isLast) onClose();
                  else goToStep(stepIdx + 1);
                }}
                className="btn-press inline-flex items-center gap-1.5 rounded-full bg-gradient-to-r from-accent-500 to-accent-600 px-3.5 py-1.5 text-xs font-semibold text-white shadow-glow hover:from-accent-600 hover:to-accent-700"
              >
                <span>{isLast ? 'Finish Tour' : step.nextLabel ?? 'Next'}</span>
                {!isLast && <ArrowRight className="h-3.5 w-3.5" />}
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}

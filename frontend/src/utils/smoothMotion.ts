/*
 * smoothMotion.ts
 * Damped cubic/quintic scroll helpers so page handoffs between the conversation
 * card and Onee Companion glide smoothly instead of snapping with native jumps.
 *
 * All animations:
 *   - Use GPU-friendly requestAnimationFrame stepping with easeOutQuint decay.
 *   - Respect the user's prefers-reduced-motion accessibility preference.
 *   - Cancel immediately on any manual wheel/touch gesture so we never fight the user.
 */

const easeOutQuint = (t: number): number => 1 - Math.pow(1 - t, 5);

const prefersReducedMotion = (): boolean => {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
    return true;
  }
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
};

let activeWindowRaf: number | null = null;
let cleanupWindowListeners: (() => void) | null = null;

export function cancelWindowScroll(): void {
  if (activeWindowRaf !== null) {
    window.cancelAnimationFrame(activeWindowRaf);
    activeWindowRaf = null;
  }
  if (cleanupWindowListeners) {
    cleanupWindowListeners();
    cleanupWindowListeners = null;
  }
}

export function smoothScrollWindowToElement(
  el: HTMLElement | null,
  options: {
    block?: 'nearest' | 'start' | 'center' | 'end';
    duration?: number;
    topOffset?: number;
    bottomMargin?: number;
  } = {}
): () => void {
  if (!el || typeof window === 'undefined') return () => {};

  const { block = 'nearest', duration = 700, topOffset = 84, bottomMargin = 28 } = options;

  cancelWindowScroll();

  const rect = el.getBoundingClientRect();
  const vh = window.innerHeight || document.documentElement.clientHeight;
  const maxScroll = Math.max(0, document.documentElement.scrollHeight - vh);
  const startY = window.scrollY;
  let targetY = startY;

  if (block === 'start') {
    targetY = startY + rect.top - topOffset;
  } else if (block === 'end') {
    targetY = startY + rect.bottom - (vh - bottomMargin);
  } else if (block === 'center') {
    targetY = startY + rect.top - Math.max(topOffset, (vh - rect.height) / 2);
  } else {
    // Nearest: scroll just enough so the element sits cleanly inside the safe viewport band.
    const aboveTop = rect.top < topOffset;
    const belowBottom = rect.bottom > vh - bottomMargin;
    if (aboveTop) {
      targetY = startY + rect.top - topOffset;
    } else if (belowBottom) {
      const fitsInBand = rect.height <= vh - topOffset - bottomMargin;
      targetY = fitsInBand
        ? startY + rect.bottom - (vh - bottomMargin)
        : startY + rect.top - topOffset;
    }
  }

  targetY = Math.max(0, Math.min(maxScroll, targetY));

  if (Math.abs(targetY - startY) < 2) {
    return () => {};
  }

  if (prefersReducedMotion() || typeof window.requestAnimationFrame !== 'function') {
    if (typeof window.scrollTo === 'function') {
      window.scrollTo({ top: targetY, behavior: 'auto' });
    }
    return () => {};
  }

  const onUserInterrupt = () => cancelWindowScroll();
  window.addEventListener('wheel', onUserInterrupt, { passive: true, once: true });
  window.addEventListener('touchstart', onUserInterrupt, { passive: true, once: true });
  cleanupWindowListeners = () => {
    window.removeEventListener('wheel', onUserInterrupt);
    window.removeEventListener('touchstart', onUserInterrupt);
  };

  const startedAt = performance.now();
  const distance = targetY - startY;

  const step = (now: number) => {
    const elapsed = now - startedAt;
    const progress = Math.min(1, elapsed / duration);
    const nextY = startY + distance * easeOutQuint(progress);
    if (typeof window.scrollTo === 'function') {
      try {
        window.scrollTo({ top: nextY, behavior: 'instant' as ScrollBehavior });
      } catch {
        window.scrollTo(0, nextY);
      }
    }
    if (progress < 1) {
      activeWindowRaf = window.requestAnimationFrame(step);
    } else {
      cancelWindowScroll();
    }
  };

  activeWindowRaf = window.requestAnimationFrame(step);
  return cancelWindowScroll;
}

const activeContainerRafs = new WeakMap<HTMLElement, () => void>();

export function smoothScrollContainerToBottom(
  el: HTMLElement | null,
  options: { duration?: number } = {}
): () => void {
  if (!el || typeof window === 'undefined') return () => {};

  activeContainerRafs.get(el)?.();

  const { duration = 560 } = options;
  const startTop = el.scrollTop;
  const targetTop = Math.max(0, el.scrollHeight - el.clientHeight);
  const distance = targetTop - startTop;

  if (Math.abs(distance) < 2) {
    return () => {};
  }

  if (prefersReducedMotion() || typeof window.requestAnimationFrame !== 'function') {
    el.scrollTop = targetTop;
    return () => {};
  }

  let rafId: number | null = null;
  let cancelled = false;

  const cancel = () => {
    cancelled = true;
    if (rafId !== null) {
      window.cancelAnimationFrame(rafId);
      rafId = null;
    }
    el.removeEventListener('wheel', cancel);
    el.removeEventListener('touchstart', cancel);
    activeContainerRafs.delete(el);
  };

  el.addEventListener('wheel', cancel, { passive: true, once: true });
  el.addEventListener('touchstart', cancel, { passive: true, once: true });
  activeContainerRafs.set(el, cancel);

  const startedAt = performance.now();
  const step = (now: number) => {
    if (cancelled) return;
    const elapsed = now - startedAt;
    const progress = Math.min(1, elapsed / duration);
    el.scrollTop = startTop + distance * easeOutQuint(progress);
    if (progress < 1) {
      rafId = window.requestAnimationFrame(step);
    } else {
      cancel();
    }
  };

  rafId = window.requestAnimationFrame(step);
  return cancel;
}

/*
 * VoicePill.tsx
 * Reusable animated microphone pill with live audio bars and elapsed timer styling.
 * Kept in the widgets library for modular reuse alongside OneeAvatarStage.
 */
import { useEffect, useState } from 'react';
import { Mic, Square } from 'lucide-react';
import './VoicePill.css';

export function VoicePill({
  listening,
  disabled = false,
  onClick,
  ariaLabel,
}: {
  listening: boolean;
  disabled?: boolean;
  onClick: () => void;
  ariaLabel?: string;
}) {
  const [seconds, setSeconds] = useState(0);

  useEffect(() => {
    if (!listening) {
      setSeconds(0);
      return;
    }
    const start = Date.now();
    const id = setInterval(() => {
      setSeconds(Math.floor((Date.now() - start) / 1000));
    }, 250);
    return () => clearInterval(id);
  }, [listening]);

  const clock = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;

  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      aria-pressed={listening}
      aria-label={ariaLabel || (listening ? 'Stop voice recording' : 'Start voice input (Groq Whisper)')}
      title={listening ? 'Click to stop & send' : 'Tap to speak (Groq Whisper STT)'}
      data-state={listening ? 'listening' : 'idle'}
      className="voice-pill shrink-0"
    >
      {listening ? (
        <>
          <span className="voice-pill__bars" aria-hidden="true">
            <span className="voice-pill__bar" />
            <span className="voice-pill__bar" />
            <span className="voice-pill__bar" />
            <span className="voice-pill__bar" />
            <span className="voice-pill__bar" />
          </span>
          <span className="font-mono text-[11px] font-semibold tabular-nums">{clock}</span>
          <Square className="h-3.5 w-3.5 fill-current" />
        </>
      ) : (
        <Mic className="h-4 w-4" />
      )}
    </button>
  );
}

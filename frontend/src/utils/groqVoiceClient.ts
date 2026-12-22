/**
 * Groq Cloud Voice Client for AntBox Assistant (Strict Groq-only STT & TTS).
 *
 * Adapted directly from OneeLpuAgent's GroqWhisperProvider + GroqOrpheusProvider:
 * - STT: MediaRecorder + Web Audio VAD (1.7s post-speech silence auto-stop,
 *   15s max duration, no-speech gate, Whisper hallucination guard) ->
 *   POST /api/v1/voice/transcribe-json (Groq whisper-large-v3)
 * - TTS: 195-char sentence/clause chunking + pipelined Web Audio API playback ->
 *   POST /api/v1/voice/speak (Groq canopylabs/orpheus-v1-english WAV)
 * - Zero browser SpeechRecognition or SpeechSynthesis fallback.
 */

import { api } from '../api/client';
import type { ChatTurn } from './assistantChatStorage';

export type OrpheusVoice = 'autumn' | 'hannah' | 'diana' | 'austin' | 'daniel' | 'troy';

export const ORPHEUS_VOICES: Array<{ id: OrpheusVoice; label: string }> = [
  { id: 'autumn', label: 'Autumn' },
  { id: 'hannah', label: 'Hannah' },
  { id: 'diana', label: 'Diana' },
  { id: 'austin', label: 'Austin' },
  { id: 'daniel', label: 'Daniel' },
  { id: 'troy', label: 'Troy' },
];

const STT_HALLUCINATION_PHRASES =
  /thank you for watching|thanks for watching|subscribe|subtitles? by|\[music\]|please stand by|see you next time|that's all for/i;

const STT_JUNK_WORDS = new Set([
  'you',
  'uh',
  'um',
  'umm',
  'hmm',
  'hm',
  'mmm',
  'ok',
  'okay',
  'yeah',
  'yep',
  'nope',
  'huh',
  'bye',
]);

export function looksLikeSttHallucination(transcript: string): boolean {
  const trimmed = transcript.trim();
  if (!trimmed) return true;
  if (STT_HALLUCINATION_PHRASES.test(trimmed)) return true;
  const tokens = trimmed.split(/\s+/).filter(Boolean);
  if (
    tokens.length < 4 &&
    tokens.every((t) => STT_JUNK_WORDS.has(t.toLowerCase().replace(/[.!?]+$/, '')))
  ) {
    return true;
  }
  return false;
}

export function chunkSpeechText(text: string, maxChars = 195): string[] {
  const cleaned = text.replace(/\s+/g, ' ').trim();
  if (!cleaned) return [];
  if (cleaned.length <= maxChars) return [cleaned];

  const parts = cleaned
    .split(/(?<=[.!?])\s+/)
    .map((p) => p.trim())
    .filter(Boolean);

  const segments: string[] = [];
  let current = '';

  for (const part of parts) {
    if (part.length <= maxChars) {
      if (current && current.length + part.length + 1 <= maxChars) {
        current = `${current} ${part}`;
      } else {
        if (current) segments.push(current);
        current = part;
      }
    } else {
      const clauses = part.split(/(?<=[,;])\s+/).map((c) => c.trim()).filter(Boolean);
      for (const cp of clauses) {
        if (current && current.length + cp.length + 1 <= maxChars) {
          current = `${current} ${cp}`;
        } else {
          if (current) segments.push(current);
          current = cp.slice(0, maxChars);
        }
      }
    }
  }

  if (current) segments.push(current);
  return segments.length ? segments : [cleaned.slice(0, maxChars)];
}

export function extractSpeakableText(turn: ChatTurn): string {
  if (turn.response?.sections) {
    const s = turn.response.sections;
    return [s.result, s.why, s.next_action].filter(Boolean).join(' ');
  }
  if (turn.response?.text) return turn.response.text;
  if (turn.text) return turn.text;
  return '';
}

function blobToBase64(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onloadend = () => resolve(String(reader.result || ''));
    reader.onerror = reject;
    reader.readAsDataURL(blob);
  });
}

export class GroqWhisperRecorder {
  private mediaRecorder: MediaRecorder | null = null;
  private audioStream: MediaStream | null = null;
  private audioChunks: Blob[] = [];
  private vadInterval: ReturnType<typeof setInterval> | null = null;
  private maxDurationTimer: ReturnType<typeof setTimeout> | null = null;
  private vadAudioCtx: AudioContext | null = null;
  private captureGeneration = 0;
  private listening = false;
  private stopRequested = false;
  private vadActive = false;
  private speechDetected = false;
  private recorderMimeType = 'audio/webm';

  public isSupported(): boolean {
    return (
      typeof navigator !== 'undefined' &&
      Boolean(navigator.mediaDevices?.getUserMedia) &&
      typeof MediaRecorder !== 'undefined'
    );
  }

  public isListening(): boolean {
    return this.listening;
  }

  public async start(callbacks: {
    onStatus: (msg: string) => void;
    onTranscript: (text: string) => void;
    onError: (msg: string) => void;
    onEnd: () => void;
  }): Promise<void> {
    if (!this.isSupported()) {
      callbacks.onError('Audio recording (MediaRecorder) is not supported in this browser.');
      callbacks.onEnd();
      return;
    }

    this.abort();
    const generation = ++this.captureGeneration;
    this.audioChunks = [];
    this.stopRequested = false;
    this.vadActive = false;
    this.speechDetected = false;

    try {
      let stream: MediaStream;
      try {
        stream = await navigator.mediaDevices.getUserMedia({
          audio: {
            channelCount: 1,
            sampleRate: 16000,
            echoCancellation: true,
            noiseSuppression: true,
          },
        });
      } catch (constraintErr) {
        if (
          constraintErr instanceof Error &&
          (constraintErr.name === 'OverconstrainedError' ||
            constraintErr.name === 'NotReadableError')
        ) {
          stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        } else {
          throw constraintErr;
        }
      }
      if (generation !== this.captureGeneration || this.stopRequested) {
        stream.getTracks().forEach((t) => t.stop());
        if (generation === this.captureGeneration) {
          this.listening = false;
          callbacks.onEnd();
        }
        return;
      }
      this.audioStream = stream;
      const candidateMimes = [
        'audio/webm;codecs=opus',
        'audio/webm',
        'audio/mp4',
        'audio/ogg;codecs=opus',
      ];
      const supportedMime =
        typeof MediaRecorder.isTypeSupported === 'function'
          ? candidateMimes.find((m) => MediaRecorder.isTypeSupported(m))
          : undefined;
      this.recorderMimeType = supportedMime || 'audio/webm';

      const recorder = supportedMime
        ? new MediaRecorder(stream, { mimeType: supportedMime })
        : new MediaRecorder(stream);
      this.mediaRecorder = recorder;

      recorder.ondataavailable = (ev) => {
        if (generation === this.captureGeneration && ev.data && ev.data.size > 0) {
          this.audioChunks.push(ev.data);
        }
      };

      recorder.onstart = () => {
        if (generation !== this.captureGeneration) return;
        this.listening = true;
        callbacks.onStatus('Listening… Speak now');
        this.setupVAD(generation, callbacks.onStatus);
        this.maxDurationTimer = setTimeout(() => {
          if (generation === this.captureGeneration && this.listening) {
            this.stop();
          }
        }, 15000);
      };

      recorder.onerror = () => {
        if (generation !== this.captureGeneration) return;
        this.cleanup();
        callbacks.onError('Microphone recording error occurred.');
        callbacks.onEnd();
      };

      recorder.onstop = () => {
        if (generation !== this.captureGeneration) return;
        void this.handleStop(generation, callbacks);
      };

      recorder.start(250);
    } catch (err) {
      if (generation !== this.captureGeneration) return;
      this.cleanup();
      const errName = err instanceof Error ? err.name : '';
      const message =
        errName === 'NotAllowedError' || errName === 'PermissionDeniedError'
          ? 'Microphone access was blocked by the browser or macOS. Ensure Chrome has Microphone permission in macOS Privacy & Security settings, then refresh.'
          : errName === 'NotFoundError' || errName === 'DevicesNotFoundError'
            ? 'No microphone device was found. Please connect a microphone and try again.'
            : errName === 'SecurityError'
              ? 'Microphone requires a secure context (localhost or HTTPS).'
              : err instanceof Error
                ? err.message
                : 'Unable to access microphone.';
      callbacks.onError(message);
      callbacks.onEnd();
    }
  }

  private setupVAD(generation: number, onStatus: (msg: string) => void): void {
    if (!this.audioStream || typeof window === 'undefined') return;
    try {
      const AudioCtx =
        window.AudioContext ||
        (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
      if (!AudioCtx) return;

      this.vadAudioCtx = new AudioCtx();
      if (this.vadAudioCtx.state === 'suspended') {
        void this.vadAudioCtx.resume();
      }
      const source = this.vadAudioCtx.createMediaStreamSource(this.audioStream);
      const analyser = this.vadAudioCtx.createAnalyser();
      analyser.fftSize = 512;
      source.connect(analyser);

      const buffer = new Float32Array(analyser.fftSize);
      let hasSpoken = false;
      let silenceStart: number | null = null;
      this.vadActive = true;

      this.vadInterval = setInterval(() => {
        if (generation !== this.captureGeneration || !this.listening) return;
        analyser.getFloatTimeDomainData(buffer);
        let sumSq = 0;
        for (let i = 0; i < buffer.length; i++) {
          sumSq += buffer[i] * buffer[i];
        }
        const rms = Math.sqrt(sumSq / buffer.length);
        if (rms > 0.018) {
          if (!hasSpoken) {
            hasSpoken = true;
            this.speechDetected = true;
            onStatus('Listening… (Speech detected)');
          }
          silenceStart = null;
        } else if (hasSpoken) {
          const now = Date.now();
          if (silenceStart === null) {
            silenceStart = now;
          } else if (now - silenceStart > 1700) {
            this.stop();
          }
        }
      }, 100);
    } catch {
      // VAD optional; manual stop / max duration timer still works.
    }
  }

  private async handleStop(
    generation: number,
    callbacks: {
      onStatus: (msg: string) => void;
      onTranscript: (text: string) => void;
      onError: (msg: string) => void;
      onEnd: () => void;
    }
  ): Promise<void> {
    this.listening = false;
    this.clearTimers();
    const vadWasActive = this.vadActive;
    const speechWasDetected = this.speechDetected;
    this.closeVad();
    const chunks = this.audioChunks;
    this.audioChunks = [];
    this.releaseStream();

    if (generation !== this.captureGeneration) return;

    if (chunks.length === 0) {
      callbacks.onError('No speech was captured.');
      callbacks.onEnd();
      return;
    }

    const blob = new Blob(chunks, { type: this.recorderMimeType });
    if (blob.size < 64 || (vadWasActive && !speechWasDetected)) {
      callbacks.onError('No speech was detected. Please try again.');
      callbacks.onEnd();
      return;
    }

    callbacks.onStatus('Transcribing with Groq Whisper…');
    try {
      const b64 = await blobToBase64(blob);
      if (generation !== this.captureGeneration) return;
      const mime = blob.type || this.recorderMimeType;
      const ext = mime.includes('mp4') ? 'mp4' : mime.includes('ogg') ? 'ogg' : 'webm';
      const res = await api.voiceTranscribeJson({
        audio_base64: b64,
        content_type: mime,
        filename: `assistant_voice.${ext}`,
      });
      if (generation !== this.captureGeneration) return;
      const transcript = (res.text || '').trim();
      if (!transcript || looksLikeSttHallucination(transcript)) {
        callbacks.onError('That sounded like background noise. Please speak clearly and try again.');
        callbacks.onEnd();
        return;
      }
      callbacks.onTranscript(transcript);
      callbacks.onEnd();
    } catch (err) {
      if (generation !== this.captureGeneration) return;
      callbacks.onError(
        err instanceof Error ? err.message : 'Groq Whisper transcription failed.'
      );
      callbacks.onEnd();
    }
  }

  public stop(): void {
    if (this.stopRequested) return;
    this.stopRequested = true;
    this.clearTimers();
    this.listening = false;
    if (this.mediaRecorder && this.mediaRecorder.state !== 'inactive') {
      try {
        this.mediaRecorder.stop();
      } catch {
        this.cleanup();
      }
    }
  }

  public abort(): void {
    this.captureGeneration += 1;
    this.stopRequested = true;
    this.cleanup();
  }

  private clearTimers(): void {
    if (this.vadInterval) {
      clearInterval(this.vadInterval);
      this.vadInterval = null;
    }
    if (this.maxDurationTimer) {
      clearTimeout(this.maxDurationTimer);
      this.maxDurationTimer = null;
    }
  }

  private closeVad(): void {
    if (this.vadAudioCtx && this.vadAudioCtx.state !== 'closed') {
      void this.vadAudioCtx.close();
      this.vadAudioCtx = null;
    }
  }

  private releaseStream(): void {
    if (this.audioStream) {
      this.audioStream.getTracks().forEach((t) => t.stop());
      this.audioStream = null;
    }
  }

  private cleanup(): void {
    this.listening = false;
    this.clearTimers();
    this.closeVad();
    if (this.mediaRecorder) {
      this.mediaRecorder.ondataavailable = null;
      this.mediaRecorder.onstart = null;
      this.mediaRecorder.onerror = null;
      this.mediaRecorder.onstop = null;
      if (this.mediaRecorder.state !== 'inactive') {
        try {
          this.mediaRecorder.stop();
        } catch {
          // ignore
        }
      }
      this.mediaRecorder = null;
    }
    this.releaseStream();
    this.audioChunks = [];
  }
}

export class GroqOrpheusSpeaker {
  private audioCtx: AudioContext | null = null;
  private activeSource: AudioBufferSourceNode | null = null;
  private fetchAbort: AbortController | null = null;
  private playGeneration = 0;

  private getAudioContext(): AudioContext {
    if (!this.audioCtx || this.audioCtx.state === 'closed') {
      const AudioCtx =
        window.AudioContext ||
        (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
      if (!AudioCtx) {
        throw new Error('Web Audio API is unavailable in this browser.');
      }
      this.audioCtx = new AudioCtx();
    }
    if (this.audioCtx.state === 'suspended') {
      void this.audioCtx.resume();
    }
    return this.audioCtx;
  }

  public stop(): void {
    this.playGeneration += 1;
    this.fetchAbort?.abort();
    this.fetchAbort = null;
    if (this.activeSource) {
      try {
        this.activeSource.stop();
      } catch {
        // ignore
      }
      this.activeSource.disconnect();
      this.activeSource = null;
    }
  }

  public async speak(
    text: string,
    voice: OrpheusVoice,
    callbacks: {
      userQuery?: string;
      naturalize?: boolean;
      onStart?: () => void;
      onEnd?: () => void;
      onError?: (msg: string) => void;
    }
  ): Promise<void> {
    this.stop();
    const generation = this.playGeneration;
    const trimmed = text.trim();
    if (!trimmed) {
      callbacks.onEnd?.();
      return;
    }

    try {
      const ctx = this.getAudioContext();
      const useNatural = callbacks.naturalize !== false;

      // When naturalize=true, send the full context once so the backend produces a
      // cohesive 2-3 sentence conversational spoken summary and returns one seamless WAV.
      const segments = useNatural ? [trimmed.slice(0, 2400)] : chunkSpeechText(trimmed, 195);
      let started = false;

      let playChain: Promise<void> = Promise.resolve();

      for (const seg of segments) {
        if (generation !== this.playGeneration) return;
        const controller = new AbortController();
        this.fetchAbort = controller;
        const wavBytes = await api.voiceSpeak(
          {
            text: seg,
            voice,
            response_format: 'wav',
            naturalize: useNatural,
            user_query: callbacks.userQuery,
          },
          controller.signal
        );
        if (generation !== this.playGeneration) return;
        const audioBuffer = await ctx.decodeAudioData(wavBytes.slice(0));
        if (generation !== this.playGeneration) return;

        playChain = playChain.then(
          () =>
            new Promise<void>((resolve) => {
              if (generation !== this.playGeneration) {
                resolve();
                return;
              }
              if (!started) {
                started = true;
                callbacks.onStart?.();
              }
              const src = ctx.createBufferSource();
              src.buffer = audioBuffer;
              src.connect(ctx.destination);
              this.activeSource = src;
              src.onended = () => {
                if (this.activeSource === src) {
                  this.activeSource = null;
                }
                resolve();
              };
              src.start(0);
            })
        );
      }

      await playChain;
      if (generation === this.playGeneration) {
        callbacks.onEnd?.();
      }
    } catch (err) {
      if (generation !== this.playGeneration) return;
      if (err instanceof Error && err.name === 'AbortError') return;
      callbacks.onError?.(
        err instanceof Error ? err.message : 'Groq Orpheus speech synthesis failed.'
      );
      callbacks.onEnd?.();
    }
  }
}

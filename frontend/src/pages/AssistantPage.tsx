/*
 * AssistantPage.tsx
 * Conversational text and Groq voice assistant powered by Onee.
 *
 * Architecture choices:
 *   - Every factual answer comes from typed backend tools over DuckDB, never guessing.
 *   - Multi-conversation history persists in localStorage (inspired by AttentionIsAllYouNeed).
 *   - Voice input uses strict Groq Whisper STT (whisper-large-v3) from the single mic
 *     control inside Onee Companion, and spoken replies go through Groq Orpheus TTS
 *     after rewriting verbose structured cards into 2 short natural sentences.
 *   - Focus dynamically moves up to the conversation feed while Onee thinks and streams,
 *     then smoothly returns back down to the Onee Companion dock once streaming settles.
 *   - Auto-scroll uses a ResizeObserver on the inner message wrapper so newly mounted
 *     Evidence grids and streamed words stay cleanly in view without covering text.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useMutation, useQuery } from '@tanstack/react-query';
import {
  AlertTriangle,
  Bot,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Clock,
  MessageSquare,
  Mic,
  PlusCircle,
  RefreshCw,
  Send,
  ShieldCheck,
  Sparkles,
  Square,
  Trash2,
  User,
  Volume2,
  VolumeX,
  Wrench,
  X,
} from 'lucide-react';
import { api } from '../api/client';
import type { AssistantChatResponse, AssistantPendingAction } from '../api/types';
import { OneeAvatarStage, type OneeCompanionMood } from '../components/OneeAvatarStage';
import { ThoughtLine } from '../components/widgets/ThoughtLine';
import { Badge, Card, GlassSelect } from '../components/ui';
import {
  type AssistantChatStore,
  type ChatTurn,
  clearAssistantChatHistory,
  createNewConversation,
  deriveConversationTitle,
  formatRelativeTime,
  loadAssistantChatStore,
  saveAssistantChatStore,
} from '../utils/assistantChatStorage';
import {
  extractSpeakableText,
  GroqOrpheusSpeaker,
  GroqWhisperRecorder,
  ORPHEUS_VOICES,
  type OrpheusVoice,
} from '../utils/groqVoiceClient';
import {
  cancelWindowScroll,
  smoothScrollContainerToBottom,
  smoothScrollWindowToElement,
} from '../utils/smoothMotion';

const GENERIC_STARTER_PROMPTS = [
  'Explain the latest recruitment overview.',
  'Summarise pending candidate reviews.',
  'Show inbox messages requiring human attention.',
  'Explain the latest evaluation results.',
  'Why did the latest release gate pass or fail?',
];

const THINKING_STAGES = [
  'Understanding your question…',
  'Querying verified DuckDB records…',
  'Checking screening rules & evidence spans…',
  'Composing your response…',
];

function getTimeGreeting(): string {
  const h = new Date().getHours();
  if (h >= 5 && h < 12) {
    return "Good morning! I'm Onee, your AntBox recruitment companion. Ask me about candidates, shortlists, or pending reviews anytime.";
  }
  if (h >= 12 && h < 17) {
    return "Good afternoon! I'm Onee. Ready to walk through candidate evidence, shortlists, or inbox handoffs?";
  }
  return "Good evening! I'm Onee. Tap the mic or pick a prompt to inspect live AntBox recruitment data.";
}

export function AssistantPage() {
  // Multi-conversation persistent store (AttentionIsAllYouNeed pattern)
  const [store, setStore] = useState<AssistantChatStore>(() => loadAssistantChatStore());
  const [showHistory, setShowHistory] = useState(false);
  const [showClearConfirm, setShowClearConfirm] = useState(false);

  const activeConv =
    store.conversations.find((c) => c.id === store.activeConversationId) ?? store.conversations[0];
  const turns = activeConv?.turns ?? [];

  const [selectedReqId, setSelectedReqId] = useState<string>('');
  const [input, setInput] = useState('');
  const [expandedTools, setExpandedTools] = useState<Record<string, boolean>>({});
  const [thinkingIdx, setThinkingIdx] = useState(0);

  // Smooth word-by-word streaming state
  const [streamingTurnId, setStreamingTurnId] = useState<string | null>(null);
  const [streamedResult, setStreamedResult] = useState<string>('');
  const [streamedWhy, setStreamedWhy] = useState<string>('');
  const [streamedText, setStreamedText] = useState<string>('');
  const streamAbortRef = useRef<boolean>(false);

  // Voice assistant state (OneeLpuAgent Groq Whisper STT + Groq Orpheus TTS)
  // Live speak defaults ON per user request (can be toggled off anytime)
  const [autoSpeak, setAutoSpeak] = useState(true);
  const [followUpPrompts, setFollowUpPrompts] = useState<string[] | null>(null);
  const [selectedVoice, setSelectedVoice] = useState<OrpheusVoice>('autumn');
  const [isListening, setIsListening] = useState(false);
  const [voiceStatus, setVoiceStatus] = useState<string | null>(null);
  const [voiceError, setVoiceError] = useState<string | null>(null);
  const [speakingTurnId, setSpeakingTurnId] = useState<string | null>(null);
  const [greetingFlash, setGreetingFlash] = useState(false);
  const lastUserQueryRef = useRef<string>('');

  const scrollRef = useRef<HTMLDivElement | null>(null);
  const chatCardRef = useRef<HTMLDivElement | null>(null);
  const chatFeedRef = useRef<HTMLDivElement | null>(null);
  const chatContentRef = useRef<HTMLDivElement | null>(null);
  const dockRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const isUserScrolledUpRef = useRef<boolean>(false);
  const wasBusyRef = useRef<boolean>(false);
  const returnFocusTimerRef = useRef<number | null>(null);
  const dockGlowTimerRef = useRef<number | null>(null);
  const introTimersRef = useRef<number[]>([]);
  const introCancelledRef = useRef<boolean>(false);
  const [dockFocused, setDockFocused] = useState(false);
  const [chatHighlighted, setChatHighlighted] = useState(false);
  const [showJumpLatest, setShowJumpLatest] = useState(false);
  const recorderRef = useRef<GroqWhisperRecorder | null>(null);
  const speakerRef = useRef<GroqOrpheusSpeaker | null>(null);

  if (!recorderRef.current) {
    recorderRef.current = new GroqWhisperRecorder();
  }
  if (!speakerRef.current) {
    speakerRef.current = new GroqOrpheusSpeaker();
  }

  useEffect(() => {
    saveAssistantChatStore(store);
  }, [store]);

  const cancelArrivalChoreography = useCallback(() => {
    introCancelledRef.current = true;
    for (const id of introTimersRef.current) {
      window.clearTimeout(id);
    }
    introTimersRef.current = [];
  }, []);

  const flashDockFocus = useCallback((durationMs = 1700) => {
    if (dockGlowTimerRef.current !== null) {
      window.clearTimeout(dockGlowTimerRef.current);
    }
    setDockFocused(true);
    dockGlowTimerRef.current = window.setTimeout(() => {
      dockGlowTimerRef.current = null;
      setDockFocused(false);
    }, durationMs);
  }, []);

  useEffect(() => {
    return () => {
      streamAbortRef.current = true;
      cancelArrivalChoreography();
      cancelWindowScroll();
      if (returnFocusTimerRef.current !== null) {
        window.clearTimeout(returnFocusTimerRef.current);
      }
      if (dockGlowTimerRef.current !== null) {
        window.clearTimeout(dockGlowTimerRef.current);
      }
      recorderRef.current?.abort();
      speakerRef.current?.stop();
    };
  }, [cancelArrivalChoreography]);

  const reqQuery = useQuery({
    queryKey: ['requirements-assistant'],
    queryFn: () => api.listRequirements(),
  });

  const dashQuery = useQuery({
    queryKey: ['dashboard-summary-assistant'],
    queryFn: () => api.dashboardSummary(),
    retry: false,
  });

  const reviewQueueQuery = useQuery({
    queryKey: ['review-queue-assistant'],
    queryFn: () => api.listReviewQueue(),
    retry: false,
  });

  // Build starter prompts dynamically from whichever dataset is loaded (demo or full cohort)
  // so no hardcoded IDs like REQ-01 or S0001 ever appear against a different database.
  const starterPrompts = useMemo(() => {
    const prompts: string[] = ['Explain the latest recruitment overview.'];
    const reqs = reqQuery.data?.items ?? [];
    const activeReq =
      selectedReqId ||
      dashQuery.data?.selected_requirement_id ||
      reqs[0]?.requirement_id ||
      '';
    const topMatches = dashQuery.data?.top_shortlisted_matches ?? [];
    const pendingCand = reviewQueueQuery.data?.items?.find((i) => !i.latest_decision)?.candidate_id
      || reviewQueueQuery.data?.items?.[0]?.candidate_id
      || '';

    prompts.push('Summarise pending candidate reviews.');
    if (activeReq) {
      prompts.push(`Generate a shortlist for ${activeReq}.`);
    }
    if (topMatches.length >= 1) {
      prompts.push(`Why was ${topMatches[0].candidate_id} shortlisted?`);
    }
    if (topMatches.length >= 2) {
      prompts.push(`Compare ${topMatches[0].candidate_id} and ${topMatches[1].candidate_id}.`);
    }
    if (pendingCand) {
      prompts.push(`Explain the review flags for ${pendingCand}.`);
    }
    prompts.push('Show inbox messages requiring human attention.');
    prompts.push('Explain the latest evaluation results.');
    return prompts.length > 0 ? prompts : GENERIC_STARTER_PROMPTS;
  }, [selectedReqId, reqQuery.data, dashQuery.data, reviewQueueQuery.data]);

  const activePrompts = followUpPrompts ?? starterPrompts;

  const voiceHealthQuery = useQuery({
    queryKey: ['voice-health'],
    queryFn: () => api.voiceHealth(),
    retry: false,
  });

  const updateActiveTurns = useCallback((updater: (prev: ChatTurn[]) => ChatTurn[]) => {
    setStore((prevStore) => {
      const updated = prevStore.conversations.map((conv) => {
        if (conv.id !== prevStore.activeConversationId) return conv;
        const nextTurns = updater(conv.turns);
        return {
          ...conv,
          turns: nextTurns,
          updatedAt: Date.now(),
          title: deriveConversationTitle(nextTurns),
        };
      });
      return { ...prevStore, conversations: updated };
    });
  }, []);

  /*
   * Keep the chat feed pinned to the newest reply smoothly:
   * - Track genuine user upward scrolling via wheel events (not programmatic height growth).
   * - Observe the inner messages container with ResizeObserver so whenever Evidence cards,
   *   Rule/Next-action blocks, or streamed words expand the height, the feed auto-scrolls
   *   cleanly to the bottom right after layout completes.
   */
  const scrollToBottom = useCallback((behavior: ScrollBehavior = 'smooth', force = false) => {
    const el = chatFeedRef.current;
    if (!el) return;
    if (!force && isUserScrolledUpRef.current) return;
    requestAnimationFrame(() => {
      if (behavior === 'auto') {
        el.scrollTop = el.scrollHeight;
      } else {
        smoothScrollContainerToBottom(el, { duration: 540 });
      }
    });
  }, []);

  const handleChatWheel = (e: React.WheelEvent<HTMLDivElement>) => {
    const el = chatFeedRef.current;
    if (!el) return;
    if (e.deltaY < -4) {
      isUserScrolledUpRef.current = true;
      setShowJumpLatest(true);
    } else if (e.deltaY > 4) {
      const distance = el.scrollHeight - el.scrollTop - el.clientHeight;
      if (distance < 72) {
        isUserScrolledUpRef.current = false;
        setShowJumpLatest(false);
      }
    }
  };

  const handleChatScroll = () => {
    const el = chatFeedRef.current;
    if (!el) return;
    const distance = el.scrollHeight - el.scrollTop - el.clientHeight;
    if (distance < 48) {
      isUserScrolledUpRef.current = false;
      setShowJumpLatest(false);
    }
  };

  useEffect(() => {
    const inner = chatContentRef.current;
    if (!inner || typeof ResizeObserver === 'undefined') return undefined;
    const observer = new ResizeObserver(() => {
      if (!isUserScrolledUpRef.current && chatFeedRef.current) {
        chatFeedRef.current.scrollTop = chatFeedRef.current.scrollHeight;
      }
    });
    observer.observe(inner);
    return () => observer.disconnect();
  }, []);

  const stopSpeaking = useCallback(() => {
    speakerRef.current?.stop();
    setSpeakingTurnId(null);
  }, []);

  const speakTurn = useCallback(
    (turn: ChatTurn, userQuery?: string) => {
      const speakable = extractSpeakableText(turn).trim();
      if (!speakable) return;
      if (speakingTurnId === turn.id) {
        stopSpeaking();
        return;
      }
      setVoiceError(null);
      setSpeakingTurnId(turn.id);
      void speakerRef.current?.speak(speakable, selectedVoice, {
        userQuery: userQuery || lastUserQueryRef.current,
        naturalize: true,
        onStart: () => setSpeakingTurnId(turn.id),
        onEnd: () => setSpeakingTurnId((curr) => (curr === turn.id ? null : curr)),
        onError: (msg) => {
          setVoiceError(msg);
          setSpeakingTurnId((curr) => (curr === turn.id ? null : curr));
        },
      });
    },
    [selectedVoice, speakingTurnId, stopSpeaking]
  );

  const streamResponseSmoothly = useCallback(
    async (resp: AssistantChatResponse) => {
      // Keep Vitest/jsdom test runs instant and deterministic
      const viteMode = (import.meta as unknown as { env?: { MODE?: string } }).env?.MODE;
      if (viteMode === 'test') return;

      streamAbortRef.current = false;
      setStreamingTurnId(resp.request_id);

      const streamField = async (
        full: string,
        setter: (val: string) => void
      ): Promise<void> => {
        const words = full.split(' ');
        let acc = '';
        for (let i = 0; i < words.length; i++) {
          if (streamAbortRef.current) return;
          acc += (i === 0 ? '' : ' ') + words[i];
          setter(acc);
          const w = words[i];
          const pause = w.endsWith('.') || w.endsWith(':') || w.endsWith('!') || w.endsWith('?');
          await new Promise((r) => setTimeout(r, pause ? 28 : 14));
        }
      };

      if (resp.sections) {
        setStreamedResult('');
        setStreamedWhy('');
        await streamField(resp.sections.result, setStreamedResult);
        if (!streamAbortRef.current && resp.sections.why) {
          await streamField(resp.sections.why, setStreamedWhy);
        }
      } else if (resp.text) {
        setStreamedText('');
        await streamField(resp.text, setStreamedText);
      }

      if (!streamAbortRef.current) {
        setStreamingTurnId(null);
      }
    },
    []
  );

  const chatMutation = useMutation({
    mutationFn: (payload: { message?: string; confirm_action?: AssistantPendingAction }) =>
      api.assistantChat({
        message: payload.message ?? '',
        requirement_id: selectedReqId || undefined,
        confirm_action: payload.confirm_action ?? undefined,
      }),
    onSuccess: (resp, variables) => {
      const assistantTurn: ChatTurn = {
        id: resp.request_id,
        role: 'assistant',
        response: resp,
        timestamp: Date.now(),
      };
      updateActiveTurns((prev) => [...prev, assistantTurn]);
      if (resp.suggested_followups && resp.suggested_followups.length > 0) {
        setFollowUpPrompts(resp.suggested_followups);
      }
      scrollToBottom();
      void streamResponseSmoothly(resp);
      if (autoSpeak) {
        speakTurn(assistantTurn, variables.message);
      }
    },
    onError: (err, variables) => {
      updateActiveTurns((prev) => [
        ...prev,
        {
          id: `err-${Date.now()}`,
          role: 'assistant',
          error: err instanceof Error ? err.message : 'Unable to reach AntBox Assistant.',
          failedQuery: variables.message,
          timestamp: Date.now(),
        },
      ]);
      scrollToBottom();
    },
  });

  // Cycle thinking phrases while backend is processing
  useEffect(() => {
    if (!chatMutation.isPending) {
      setThinkingIdx(0);
      return;
    }
    const timer = setInterval(() => {
      setThinkingIdx((i) => (i + 1) % THINKING_STAGES.length);
    }, 1500);
    return () => clearInterval(timer);
  }, [chatMutation.isPending]);

  // Continuously keep the latest message, thinking trace, and streaming words in view
  useEffect(() => {
    scrollToBottom(streamingTurnId ? 'auto' : 'smooth');
  }, [
    turns.length,
    chatMutation.isPending,
    thinkingIdx,
    streamedResult,
    streamedWhy,
    streamedText,
    streamingTurnId,
    voiceStatus,
    scrollToBottom,
  ]);

  const sendMessage = useCallback(
    (text: string) => {
      const trimmed = text.trim();
      if (!trimmed || chatMutation.isPending) return;
      cancelArrivalChoreography();
      streamAbortRef.current = true;
      setStreamingTurnId(null);
      stopSpeaking();
      setVoiceError(null);
      isUserScrolledUpRef.current = false;
      setShowJumpLatest(false);
      lastUserQueryRef.current = trimmed;
      updateActiveTurns((prev) => [
        ...prev,
        { id: `u-${Date.now()}`, role: 'user', text: trimmed, timestamp: Date.now() },
      ]);
      setInput('');
      scrollToBottom('smooth', true);
      chatMutation.mutate({ message: trimmed });
    },
    [cancelArrivalChoreography, chatMutation, scrollToBottom, stopSpeaking, updateActiveTurns]
  );

  const toggleMicrophone = () => {
    const recorder = recorderRef.current;
    if (!recorder) return;

    if (isListening) {
      recorder.stop();
      return;
    }

    // Barge-in: stop any active TTS before opening microphone
    stopSpeaking();
    setVoiceError(null);
    setIsListening(true);
    setVoiceStatus('Initializing microphone…');

    void recorder.start({
      onStatus: (msg) => setVoiceStatus(msg),
      onTranscript: (transcript) => {
        setVoiceStatus(null);
        setIsListening(false);
        sendMessage(transcript);
      },
      onError: (errMsg) => {
        setVoiceError(errMsg);
        setVoiceStatus(null);
        setIsListening(false);
      },
      onEnd: () => {
        setIsListening(false);
        setVoiceStatus(null);
      },
    });
  };

  const handleOneePokeGreet = () => {
    if (isListening || chatMutation.isPending || speakingTurnId) return;
    const greet = getTimeGreeting();
    setGreetingFlash(true);
    setTimeout(() => setGreetingFlash(false), 2600);
    const turn: ChatTurn = {
      id: `greet-${Date.now()}`,
      role: 'assistant',
      text: greet,
      timestamp: Date.now(),
    };
    updateActiveTurns((prev) => [...prev, turn]);
    scrollToBottom();
    if (autoSpeak) {
      speakTurn(turn, 'hello');
    }
  };

  const confirmPendingAction = (turnId: string, action: AssistantPendingAction) => {
    if (chatMutation.isPending) return;
    stopSpeaking();
    updateActiveTurns((prev) => [
      ...prev.map((t) => (t.id === turnId ? { ...t, confirmedActionDone: true } : t)),
      {
        id: `confirm-${Date.now()}`,
        role: 'user',
        text: `Confirmed: ${action.description}`,
        timestamp: Date.now(),
      },
    ]);
    chatMutation.mutate({ confirm_action: action });
  };

  const cancelPendingAction = (turnId: string) => {
    updateActiveTurns((prev) => [
      ...prev.map((t) => (t.id === turnId ? { ...t, confirmedActionDone: true } : t)),
      {
        id: `cancel-${Date.now()}`,
        role: 'assistant',
        text: 'Action cancelled. No records were modified.',
        timestamp: Date.now(),
      },
    ]);
  };

  const handleNewChat = () => {
    streamAbortRef.current = true;
    setStreamingTurnId(null);
    stopSpeaking();
    const fresh = createNewConversation();
    setStore((prev) => ({
      activeConversationId: fresh.id,
      conversations: [fresh, ...prev.conversations],
    }));
    setShowHistory(false);
    setVoiceError(null);
    setFollowUpPrompts(null);
  };

  const handleSwitchConversation = (convId: string) => {
    streamAbortRef.current = true;
    setStreamingTurnId(null);
    stopSpeaking();
    setStore((prev) => ({ ...prev, activeConversationId: convId }));
    setShowHistory(false);
  };

  const handleDeleteConversation = (convId: string, e: React.MouseEvent) => {
    e.stopPropagation();
    setStore((prev) => {
      const remaining = prev.conversations.filter((c) => c.id !== convId);
      if (remaining.length === 0) {
        const fresh = createNewConversation();
        return { activeConversationId: fresh.id, conversations: [fresh] };
      }
      const nextActive =
        convId === prev.activeConversationId ? remaining[0].id : prev.activeConversationId;
      return { activeConversationId: nextActive, conversations: remaining };
    });
  };

  const handleConfirmClearAll = () => {
    streamAbortRef.current = true;
    setStreamingTurnId(null);
    stopSpeaking();
    clearAssistantChatHistory();
    const fresh = createNewConversation();
    setStore({ activeConversationId: fresh.id, conversations: [fresh] });
    setShowClearConfirm(false);
    setShowHistory(false);
  };

  const toggleTools = (id: string) =>
    setExpandedTools((prev) => ({ ...prev, [id]: !prev[id] }));

  const sortedConversations = [...store.conversations].sort((a, b) => b.updatedAt - a.updatedAt);
  const voiceReady = voiceHealthQuery.data?.has_voice_key ?? false;

  const oneeMood: OneeCompanionMood = isListening
    ? 'listening'
    : chatMutation.isPending
      ? 'thinking'
      : streamingTurnId
        ? 'streaming'
        : speakingTurnId
          ? 'speaking'
          : voiceError
            ? 'error'
            : greetingFlash
              ? 'greeting'
              : 'idle';

  const isAssistantBusy = chatMutation.isPending || Boolean(streamingTurnId);

  // Arrival choreography when navigating from Dashboard to AI Assistant:
  // 1) Smoothly glide the chat feed down to the latest message so you see where you left off.
  // 2) Smoothly glide the viewport down to Onee Companion and gently focus the composer.
  // Cancels instantly if the user scrolls, clicks, or starts interacting.
  useEffect(() => {
    const viteMode = (import.meta as unknown as { env?: { MODE?: string } }).env?.MODE;
    if (viteMode === 'test') return undefined;
    // Let the guided Product Tour own viewport scrolling when navigating via tour steps.
    if (document.documentElement.dataset.tourOpen === 'true') return undefined;

    introCancelledRef.current = false;
    const cancelOnUserAction = () => cancelArrivalChoreography();
    window.addEventListener('wheel', cancelOnUserAction, { passive: true, once: true });
    window.addEventListener('touchstart', cancelOnUserAction, { passive: true, once: true });

    const step1 = window.setTimeout(() => {
      if (introCancelledRef.current) return;
      setChatHighlighted(true);
      smoothScrollContainerToBottom(chatFeedRef.current, { duration: 640 });
    }, 180);

    const step2 = window.setTimeout(() => {
      if (introCancelledRef.current) return;
      setChatHighlighted(false);
      smoothScrollWindowToElement(dockRef.current, {
        block: 'end',
        duration: 820,
        bottomMargin: 24,
      });
      inputRef.current?.focus({ preventScroll: true });
      flashDockFocus(1800);
    }, 880);

    introTimersRef.current = [step1, step2];

    return () => {
      window.removeEventListener('wheel', cancelOnUserAction);
      window.removeEventListener('touchstart', cancelOnUserAction);
      cancelArrivalChoreography();
    };
  }, [cancelArrivalChoreography, flashDockFocus]);

  // Dynamically hand focus between the chat feed (while thinking/streaming) and
  // the Onee Companion dock (once the streamed answer settles or mic is activated).
  useEffect(() => {
    if (returnFocusTimerRef.current !== null) {
      window.clearTimeout(returnFocusTimerRef.current);
      returnFocusTimerRef.current = null;
    }

    if (isAssistantBusy && !wasBusyRef.current) {
      cancelArrivalChoreography();
      setDockFocused(false);
      setChatHighlighted(true);
      smoothScrollWindowToElement(chatCardRef.current, {
        block: 'nearest',
        duration: 640,
        topOffset: 80,
      });
      scrollToBottom('smooth', true);
    } else if (!isAssistantBusy && wasBusyRef.current) {
      setChatHighlighted(false);
      // Wait briefly so the last streamed sentence settles comfortably before returning to Onee.
      const viteMode = (import.meta as unknown as { env?: { MODE?: string } }).env?.MODE;
      if (viteMode !== 'test' && !isUserScrolledUpRef.current) {
        returnFocusTimerRef.current = window.setTimeout(() => {
          returnFocusTimerRef.current = null;
          if (isUserScrolledUpRef.current) return;
          smoothScrollWindowToElement(dockRef.current, {
            block: 'end',
            duration: 780,
            bottomMargin: 24,
          });
          inputRef.current?.focus({ preventScroll: true });
          flashDockFocus(1700);
        }, 480);
      }
    }

    wasBusyRef.current = isAssistantBusy;
  }, [isAssistantBusy, cancelArrivalChoreography, flashDockFocus, scrollToBottom]);

  // When the user activates the microphone, smoothly bring the Onee dock into focus.
  useEffect(() => {
    if (!isListening) return;
    cancelArrivalChoreography();
    setChatHighlighted(false);
    setDockFocused(true);
    smoothScrollWindowToElement(dockRef.current, {
      block: 'end',
      duration: 620,
      bottomMargin: 24,
    });
    inputRef.current?.focus({ preventScroll: true });
  }, [isListening, cancelArrivalChoreography]);

  // Single route transition runs in App.tsx so this wrapper avoids double-blur stacking.
  return (
    <div className="mx-auto max-w-4xl space-y-5">
      {/* Header */}
      <div
        id="tour-assistant-header"
        className="flex flex-col justify-between gap-3 sm:flex-row sm:items-end"
      >
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-ink dark:text-white">
            AI Assistant
          </h1>
          <p className="mt-1 text-sm text-ink-secondary dark:text-slate-400">
            Conversational text & natural voice interface to AntBox’s verified screening,
            candidate, inbox and evaluation tools.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {reqQuery.data?.items && reqQuery.data.items.length > 0 && (
            <div className="flex items-center gap-2 text-xs text-ink-secondary dark:text-slate-400">
              <span>Context:</span>
              <GlassSelect
                ariaLabel="Context requirement for assistant"
                value={selectedReqId}
                align="right"
                onChange={(val) => setSelectedReqId(val)}
                options={[
                  {
                    value: '',
                    label: 'Auto-detect requirement',
                    description: 'Infers REQ-XX from your message',
                  },
                  ...reqQuery.data.items.map((r) => ({
                    value: r.requirement_id,
                    label: `${r.requirement_id} - ${r.role_title}`,
                    description: r.needs_clarification ? 'Needs clarification' : r.partner_name || 'Ready',
                  })),
                ]}
              />
            </div>
          )}
        </div>
      </div>

      {/* Conversation Workspace (focuses smoothly on arrival & while Onee thinks/streams) */}
      <div id="tour-assistant-feed" ref={chatCardRef} className="scroll-mt-20">
        <Card
          className={`focus-card-transition relative overflow-hidden ${
            isAssistantBusy || chatHighlighted
              ? 'focus-aura-pulse border-accent-400/80 shadow-[0_0_0_3px_rgba(147,51,234,0.14),0_14px_38px_-14px_rgba(147,51,234,0.32)]'
              : ''
          }`}
        >
        {/* Toolbar: History, New Chat, Voice Controls */}
        <div
          id="tour-assistant-toolbar"
          className="mb-4 flex flex-wrap items-center justify-between gap-2 border-b border-line pb-3 dark:border-line-dark"
        >
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setShowHistory((v) => !v)}
              aria-label="Toggle chat history"
              className={`btn-press inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs font-medium transition-all ${
                showHistory
                  ? 'border-accent-500 bg-accent-500 text-white shadow-sm'
                  : 'border-line bg-surface-muted text-ink hover:border-accent-400 dark:border-line-dark dark:bg-surface-dark-muted dark:text-slate-200'
              }`}
            >
              <Clock className="h-3.5 w-3.5" />
              <span>History ({store.conversations.length})</span>
            </button>
            <button
              type="button"
              onClick={handleNewChat}
              aria-label="New conversation"
              className="btn-press inline-flex items-center gap-1.5 rounded-full border border-line bg-surface-muted px-3 py-1.5 text-xs font-medium text-ink transition-all hover:border-accent-400 dark:border-line-dark dark:bg-surface-dark-muted dark:text-slate-200"
            >
              <PlusCircle className="h-3.5 w-3.5" />
              <span>New chat</span>
            </button>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {speakingTurnId && (
              <button
                type="button"
                onClick={stopSpeaking}
                className="btn-press animate-panel-open inline-flex items-center gap-1 rounded-full bg-danger px-3 py-1.5 text-xs font-semibold text-white"
              >
                <Square className="h-3 w-3 fill-current" />
                <span>Stop speaking</span>
              </button>
            )}
            <button
              type="button"
              onClick={() => {
                if (autoSpeak) stopSpeaking();
                setAutoSpeak((v) => !v);
              }}
              aria-pressed={autoSpeak}
              className={`btn-press inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs font-medium transition-all ${
                autoSpeak
                  ? 'border-accent-500 bg-accent-50 text-accent-700 dark:bg-accent-700/20 dark:text-accent-200'
                  : 'border-line bg-surface-muted text-ink-secondary hover:text-ink dark:border-line-dark dark:bg-surface-dark-muted dark:text-slate-300'
              }`}
              title="Automatically speak a natural conversational summary using Groq Orpheus"
            >
              {autoSpeak ? <Volume2 className="h-3.5 w-3.5" /> : <VolumeX className="h-3.5 w-3.5" />}
              <span>Auto-speak {autoSpeak ? 'On' : 'Off'}</span>
            </button>
            <GlassSelect
              ariaLabel="Groq Orpheus voice"
              value={selectedVoice}
              align="right"
              onChange={(val) => setSelectedVoice(val as OrpheusVoice)}
              options={ORPHEUS_VOICES.map((v) => ({
                value: v.id,
                label: `Voice: ${v.label}`,
              }))}
            />
          </div>
        </div>

        {/* Slide-out Chat History Drawer */}
        {showHistory && (
          <div className="absolute inset-0 z-30 flex">
            <div
              className="animate-backdrop-in absolute inset-0 bg-black/25 backdrop-blur-sm"
              onClick={() => setShowHistory(false)}
            />
            <div className="animate-slide-in-left relative z-40 flex h-full w-72 max-w-[85%] flex-col border-r border-line bg-white/95 shadow-2xl backdrop-blur-xl dark:border-line-dark dark:bg-surface-dark/95">
              <div className="flex items-center justify-between border-b border-line px-4 py-3 dark:border-line-dark">
                <div className="flex items-center gap-2 text-xs font-semibold text-ink dark:text-white">
                  <Clock className="h-4 w-4 text-accent-500" />
                  <span>Chat History</span>
                </div>
                <div className="flex items-center gap-1">
                  <button
                    type="button"
                    onClick={handleNewChat}
                    title="New conversation"
                    className="rounded-lg p-1.5 text-ink-secondary transition-colors hover:bg-surface-muted hover:text-ink dark:hover:bg-surface-dark-muted"
                  >
                    <PlusCircle className="h-4 w-4" />
                  </button>
                  <button
                    type="button"
                    onClick={() => setShowHistory(false)}
                    title="Close history"
                    className="rounded-lg p-1.5 text-ink-secondary transition-colors hover:bg-surface-muted hover:text-ink dark:hover:bg-surface-dark-muted"
                  >
                    <X className="h-4 w-4" />
                  </button>
                </div>
              </div>

              <div className="flex-1 space-y-1 overflow-y-auto p-2">
                {sortedConversations.length === 0 ? (
                  <div className="flex flex-col items-center justify-center py-10 text-center text-xs text-ink-secondary">
                    <MessageSquare className="mb-2 h-6 w-6 opacity-40" />
                    <p>No conversations yet.</p>
                  </div>
                ) : (
                  sortedConversations.map((conv) => {
                    const isActive = conv.id === store.activeConversationId;
                    const qCount = conv.turns.filter((t) => t.role === 'user').length;
                    return (
                      <div
                        key={conv.id}
                        role="button"
                        tabIndex={0}
                        onClick={() => handleSwitchConversation(conv.id)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter' || e.key === ' ') {
                            e.preventDefault();
                            handleSwitchConversation(conv.id);
                          }
                        }}
                        className={`group flex cursor-pointer items-start justify-between gap-2 rounded-xl border p-2.5 text-left transition-all ${
                          isActive
                            ? 'border-accent-400 bg-accent-50/70 dark:border-accent-500/50 dark:bg-accent-700/20'
                            : 'border-transparent hover:border-line hover:bg-surface-muted dark:hover:border-line-dark dark:hover:bg-surface-dark-muted'
                        }`}
                      >
                        <div className="min-w-0 flex-1">
                          <p className="truncate text-xs font-semibold text-ink dark:text-white">
                            {conv.title}
                          </p>
                          <p className="mt-0.5 text-[10px] text-ink-secondary dark:text-slate-400">
                            {formatRelativeTime(conv.updatedAt)}
                            {qCount > 0 ? ` · ${qCount} ${qCount === 1 ? 'prompt' : 'prompts'}` : ''}
                          </p>
                        </div>
                        <button
                          type="button"
                          onClick={(e) => handleDeleteConversation(conv.id, e)}
                          title="Delete conversation"
                          aria-label="Delete conversation"
                          className="rounded-lg p-1 text-ink-secondary opacity-0 transition-opacity hover:bg-danger-soft hover:text-danger group-hover:opacity-100"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    );
                  })
                )}
              </div>

              <div className="border-t border-line p-3 dark:border-line-dark">
                <button
                  type="button"
                  onClick={() => setShowClearConfirm(true)}
                  className="btn-press inline-flex w-full items-center justify-center gap-1.5 rounded-xl border border-danger/30 bg-danger-soft px-3 py-2 text-xs font-semibold text-danger hover:opacity-90"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                  <span>Clear All History</span>
                </button>
              </div>
            </div>
          </div>
        )}

        {/* Clear All Confirmation Modal */}
        {showClearConfirm && (
          <div className="animate-backdrop-in absolute inset-0 z-50 flex items-center justify-center bg-black/40 p-4 backdrop-blur-sm">
            <div className="animate-modal-in w-full max-w-sm space-y-4 rounded-2xl border border-line bg-white p-5 shadow-2xl dark:border-line-dark dark:bg-surface-dark">
              <div className="flex items-start gap-3">
                <span className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-danger-soft text-danger">
                  <Trash2 className="h-4 w-4" />
                </span>
                <div>
                  <h4 className="text-sm font-semibold text-ink dark:text-white">
                    Clear all chat history?
                  </h4>
                  <p className="mt-1 text-xs text-ink-secondary dark:text-slate-400">
                    This permanently removes all {store.conversations.length} saved conversation
                    {store.conversations.length === 1 ? '' : 's'} from this browser.
                  </p>
                </div>
              </div>
              <div className="flex justify-end gap-2">
                <button
                  type="button"
                  onClick={() => setShowClearConfirm(false)}
                  className="btn-press rounded-full border border-line px-4 py-1.5 text-xs font-medium text-ink dark:border-line-dark dark:text-slate-200"
                >
                  Cancel
                </button>
                <button
                  type="button"
                  onClick={handleConfirmClearAll}
                  className="btn-press rounded-full bg-danger px-4 py-1.5 text-xs font-semibold text-white"
                >
                  Clear All
                </button>
              </div>
            </div>
          </div>
        )}

        <div className="relative space-y-4">
          <div
            ref={chatFeedRef}
            onWheel={handleChatWheel}
            onScroll={handleChatScroll}
            className="max-h-[540px] overflow-y-auto pr-3"
            aria-live="polite"
          >
            <div ref={chatContentRef} className="space-y-4 pb-2">
            {turns.map((turn) => {
              const resp = turn.response;
              const sections = resp?.sections;
              const isUser = turn.role === 'user';
              const isStreamingThis = streamingTurnId === turn.id;
              const isSpeakingThis = speakingTurnId === turn.id;
              const canSpeak = !isUser && !turn.error && Boolean(extractSpeakableText(turn));

              const displayedResult =
                isStreamingThis && sections ? streamedResult : sections?.result ?? '';
              const displayedWhy =
                isStreamingThis && sections ? streamedWhy : sections?.why ?? '';
              const displayedRespText =
                isStreamingThis && resp?.text && !sections ? streamedText : resp?.text ?? '';

              return (
                <div
                  key={turn.id}
                  className={`animate-message-in flex gap-3 ${isUser ? 'justify-end' : 'justify-start'}`}
                >
                  {!isUser && (
                    <span className="mt-0.5 inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-accent-500 text-white shadow-sm">
                      <Bot className="h-4 w-4" />
                    </span>
                  )}

                  <div
                    className={`max-w-[88%] rounded-2xl px-4 py-3 text-sm transition-shadow duration-200 ${
                      isUser
                        ? 'bg-ink text-white shadow-sm dark:bg-accent-500'
                        : 'border border-line bg-surface-muted/70 text-ink shadow-xs dark:border-line-dark dark:bg-surface-dark-muted/70 dark:text-slate-100'
                    }`}
                  >
                    {turn.error && (
                      <div className="flex flex-wrap items-center justify-between gap-3 text-xs text-danger">
                        <div className="flex items-start gap-2">
                          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
                          <span>{turn.error}</span>
                        </div>
                        {turn.failedQuery && (
                          <button
                            type="button"
                            onClick={() => sendMessage(turn.failedQuery!)}
                            className="btn-press inline-flex items-center gap-1 rounded-full bg-danger px-3 py-1 text-[11px] font-semibold text-white hover:opacity-90"
                          >
                            <RefreshCw className="h-3 w-3" />
                            <span>Retry</span>
                          </button>
                        )}
                      </div>
                    )}

                    {turn.text && (
                      <p className="whitespace-pre-line text-xs leading-relaxed">{turn.text}</p>
                    )}

                    {resp?.text && !sections && (
                      <p className="whitespace-pre-line text-xs leading-relaxed">
                        {displayedRespText}
                        {isStreamingThis && <span className="streaming-cursor" />}
                      </p>
                    )}

                    {/* Structured Result / Why / Evidence / Rule / Next action */}
                    {sections && (
                      <div className="space-y-3 text-xs">
                        <div>
                          <p className="text-[10px] font-semibold uppercase tracking-wider text-ink-secondary dark:text-slate-400">
                            Result
                          </p>
                          <p className="mt-0.5 font-medium text-ink dark:text-white">
                            {displayedResult}
                            {isStreamingThis && !displayedWhy && (
                              <span className="streaming-cursor" />
                            )}
                          </p>
                        </div>

                        {(!isStreamingThis || displayedWhy) && (
                          <div className="animate-panel-open">
                            <p className="text-[10px] font-semibold uppercase tracking-wider text-ink-secondary dark:text-slate-400">
                              Why
                            </p>
                            <p className="mt-0.5 text-ink-secondary dark:text-slate-300">
                              {displayedWhy}
                              {isStreamingThis && <span className="streaming-cursor" />}
                            </p>
                          </div>
                        )}

                        {!isStreamingThis && sections.evidence.length > 0 && (() => {
                          /*
                           * Adapt evidence layout automatically based on item density:
                           * short metric/fact pairs (e.g. Overview counts, Release gates)
                           * render in a compact 2-column grid so Result, Why, Evidence, Rule,
                           * and Next Action all fit comfortably without vertical bloat.
                           */
                          const isCompactGrid = sections.evidence.every(
                            (ev) => !ev.quote || ev.quote.length <= 42
                          );
                          return (
                            <div className="animate-panel-open">
                              <p className="text-[10px] font-semibold uppercase tracking-wider text-ink-secondary dark:text-slate-400">
                                Evidence ({sections.evidence.length})
                              </p>
                              <ul
                                className={`mt-1.5 grid gap-2 ${
                                  isCompactGrid ? 'sm:grid-cols-2' : 'grid-cols-1'
                                }`}
                              >
                                {sections.evidence.map((ev, idx) => (
                                  <li
                                    key={idx}
                                    className="card-lift rounded-xl border border-line bg-white px-3 py-2 transition-all duration-200 hover:border-accent-300 dark:border-line-dark dark:bg-surface-dark"
                                  >
                                    <div className="flex flex-wrap items-center justify-between gap-1.5">
                                      <span className="font-semibold text-ink dark:text-white">
                                        {ev.label}
                                      </span>
                                      {ev.verified !== null && ev.verified !== undefined && (
                                        <Badge tone={ev.verified ? 'success' : 'warning'}>
                                          {ev.verified ? 'Verified' : 'Unverified'}
                                        </Badge>
                                      )}
                                    </div>
                                    {ev.quote && (
                                      <p
                                        className={`mt-0.5 ${
                                          isCompactGrid
                                            ? 'font-mono text-sm font-semibold tabular-nums text-accent-600 dark:text-accent-300'
                                            : 'italic text-ink-secondary dark:text-slate-300'
                                        }`}
                                      >
                                        {isCompactGrid ? ev.quote : `“${ev.quote}”`}
                                      </p>
                                    )}
                                    {ev.source && (
                                      <p className="mt-0.5 truncate font-mono text-[10px] text-ink-secondary dark:text-slate-400">
                                        {ev.source}
                                      </p>
                                    )}
                                  </li>
                                ))}
                              </ul>
                            </div>
                          );
                        })()}

                        {!isStreamingThis && (
                          <div className="animate-panel-open grid gap-2 border-t border-line pt-2.5 sm:grid-cols-2 dark:border-line-dark">
                            <div>
                              <p className="text-[10px] font-semibold uppercase tracking-wider text-ink-secondary dark:text-slate-400">
                                Rule
                              </p>
                              <p className="mt-0.5 flex items-start gap-1 text-ink-secondary dark:text-slate-300">
                                <ShieldCheck className="mt-0.5 h-3.5 w-3.5 shrink-0 text-success" />
                                <span>{sections.rule}</span>
                              </p>
                            </div>
                            <div>
                              <p className="text-[10px] font-semibold uppercase tracking-wider text-ink-secondary dark:text-slate-400">
                                Next action
                              </p>
                              <p className="mt-0.5 font-medium text-ink dark:text-white">
                                {sections.next_action}
                              </p>
                            </div>
                          </div>
                        )}
                      </div>
                    )}

                    {/* Confirmation prompt for consequential actions */}
                    {resp?.pending_action && !turn.confirmedActionDone && (
                      <div className="animate-panel-open mt-3 rounded-xl border border-warning/30 bg-warning-soft p-3 text-xs dark:bg-amber-950/40">
                        <p className="font-semibold text-ink dark:text-amber-100">
                          Confirmation required: {resp.pending_action.description}
                        </p>
                        <div className="mt-2 flex gap-2">
                          <button
                            type="button"
                            disabled={chatMutation.isPending}
                            onClick={() => confirmPendingAction(turn.id, resp.pending_action!)}
                            className="btn-press inline-flex items-center gap-1 rounded-full bg-accent-500 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-accent-600 disabled:opacity-50"
                          >
                            <CheckCircle2 className="h-3.5 w-3.5" />
                            Confirm & execute
                          </button>
                          <button
                            type="button"
                            disabled={chatMutation.isPending}
                            onClick={() => cancelPendingAction(turn.id)}
                            className="btn-press rounded-full border border-line bg-white px-3.5 py-1.5 text-xs font-medium text-ink dark:border-line-dark dark:bg-surface-dark dark:text-slate-200"
                          >
                            Cancel
                          </button>
                        </div>
                      </div>
                    )}

                    {/* Footer: Listen (natural spoken summary via Groq Orpheus) + Expandable tool execution */}
                    {!isStreamingThis && (canSpeak || (resp && resp.tool_calls.length > 0)) && (
                      <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 border-t border-line pt-2 dark:border-line-dark">
                        <div>
                          {resp && resp.tool_calls.length > 0 && (
                            <button
                              type="button"
                              onClick={() => toggleTools(turn.id)}
                              className="inline-flex items-center gap-1.5 text-[11px] font-medium text-ink-secondary transition-colors hover:text-ink dark:text-slate-400 dark:hover:text-white"
                            >
                              {expandedTools[turn.id] ? (
                                <ChevronDown className="h-3 w-3" />
                              ) : (
                                <ChevronRight className="h-3 w-3" />
                              )}
                              <Wrench className="h-3 w-3" />
                              <span>
                                {resp.tool_calls.length} tool call
                                {resp.tool_calls.length === 1 ? '' : 's'} · {resp.provider_used} ·{' '}
                                {resp.latency_ms.toFixed(1)} ms
                              </span>
                            </button>
                          )}
                        </div>

                        {canSpeak && (
                          <button
                            type="button"
                            onClick={() => speakTurn(turn)}
                            className={`btn-press inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-[11px] font-medium transition-all ${
                              isSpeakingThis
                                ? 'bg-accent-500 text-white shadow-sm'
                                : 'text-ink-secondary hover:bg-white hover:text-ink dark:text-slate-400 dark:hover:bg-surface-dark dark:hover:text-white'
                            }`}
                            title={
                              isSpeakingThis
                                ? 'Stop voice playback'
                                : 'Hear a natural spoken summary via Groq Orpheus'
                            }
                          >
                            {isSpeakingThis ? (
                              <>
                                <Square className="h-3 w-3 fill-current" />
                                <span>Stop</span>
                              </>
                            ) : (
                              <>
                                <Volume2 className="h-3 w-3" />
                                <span>Listen</span>
                              </>
                            )}
                          </button>
                        )}
                      </div>
                    )}

                    {resp && resp.tool_calls.length > 0 && expandedTools[turn.id] && (
                      <div className="animate-panel-open mt-2 space-y-1 font-mono text-[10px] text-ink-secondary dark:text-slate-400">
                        {resp.tool_calls.map((tc, idx) => (
                          <div
                            key={idx}
                            className="flex flex-wrap items-center justify-between gap-2 rounded-lg bg-white px-2.5 py-1.5 dark:bg-surface-dark"
                          >
                            <span>
                              {tc.tool} ({tc.status})
                            </span>
                            <span>{tc.latency_ms.toFixed(1)} ms</span>
                          </div>
                        ))}
                        <p className="pt-1">
                          Request: {resp.request_id} · Tokens: {resp.total_tokens} · Est. cost: $
                          {resp.estimated_cost_usd.toFixed(5)}
                        </p>
                      </div>
                    )}
                  </div>

                  {isUser && (
                    <span className="mt-0.5 inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-surface-muted text-ink dark:bg-surface-dark-muted dark:text-white">
                      <User className="h-4 w-4" />
                    </span>
                  )}
                </div>
              );
            })}

            {chatMutation.isPending && (
              <div className="animate-panel-open flex gap-3 justify-start">
                <span className="mt-0.5 inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-accent-500 text-white shadow-sm">
                  <Bot className="h-4 w-4" />
                </span>
                <ThoughtLine
                  working
                  label="Thinking"
                  steps={THINKING_STAGES.slice(0, thinkingIdx + 1)}
                />
              </div>
            )}
            <div ref={scrollRef} />
            </div>
          </div>

          {showJumpLatest && (
            <div className="flex justify-center pt-1">
              <button
                type="button"
                onClick={() => {
                  isUserScrolledUpRef.current = false;
                  setShowJumpLatest(false);
                  scrollToBottom('smooth', true);
                }}
                className="animate-panel-open btn-press inline-flex items-center gap-1.5 rounded-full border border-accent-300 bg-white/95 px-3.5 py-1 text-xs font-medium text-accent-700 shadow-card-hover backdrop-blur-md hover:bg-accent-50 dark:border-accent-700/50 dark:bg-surface-dark/95 dark:text-accent-200"
              >
                <ChevronDown className="h-3.5 w-3.5" />
                <span>Jump to latest</span>
              </button>
            </div>
          )}
        </div>
        </Card>
      </div>

      {/* Unified Onee Companion + Single Mic + Chat Composer + Minimal Suggested Prompts */}
      <div id="tour-onee-stage" ref={dockRef} className="scroll-mb-6">
        <OneeAvatarStage
          mood={oneeMood}
          statusText={voiceStatus || (chatMutation.isPending ? THINKING_STAGES[thinkingIdx] : null)}
          isListening={isListening}
          isSpeaking={Boolean(speakingTurnId)}
          voiceReady={voiceReady}
          focused={dockFocused}
          disabled={chatMutation.isPending}
          onMicClick={toggleMicrophone}
          onPokeGreet={handleOneePokeGreet}
        >
          {(voiceStatus || voiceError) && (
            <div
              className={`animate-panel-open mb-2.5 flex items-center justify-between gap-2 rounded-xl px-3 py-1.5 text-xs ${
                voiceError
                  ? 'border border-danger/30 bg-danger-soft text-danger'
                  : 'border border-accent-300 bg-accent-50 text-accent-700 dark:border-accent-700/40 dark:bg-accent-700/20 dark:text-accent-200'
              }`}
            >
              <div className="flex items-center gap-2">
                {voiceError ? (
                  <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
                ) : (
                  <Mic className="h-3.5 w-3.5 shrink-0 animate-pulse" />
                )}
                <span>{voiceError || voiceStatus}</span>
              </div>
              {voiceError && (
                <button
                  type="button"
                  onClick={() => setVoiceError(null)}
                  className="text-xs font-semibold hover:underline"
                >
                  Dismiss
                </button>
              )}
            </div>
          )}

          <div id="tour-assistant-composer" className="space-y-2.5">
          <form
            onSubmit={(e) => {
              e.preventDefault();
              sendMessage(input);
            }}
            className="flex items-center gap-2"
          >
            <label className="sr-only" htmlFor="assistant-message-input">
              Ask Onee
            </label>
            <input
              ref={inputRef}
              id="assistant-message-input"
              type="text"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder="Ask Onee anything about candidates, shortlists, inbox handoffs, or evals..."
              className="h-10 flex-1 rounded-full border border-line bg-surface-muted px-4 text-xs text-ink placeholder:text-ink-secondary transition-all focus:border-accent-500 focus:bg-white focus:outline-none focus:ring-2 focus:ring-accent-500/15 dark:border-line-dark dark:bg-surface-dark-muted dark:text-white"
            />
            <button
              type="submit"
              disabled={!input.trim() || chatMutation.isPending}
              className="btn-press inline-flex h-10 shrink-0 items-center gap-1.5 rounded-full bg-gradient-to-r from-accent-500 to-accent-600 px-5 text-xs font-semibold text-white shadow-glow hover:from-accent-600 hover:to-accent-700 disabled:opacity-50"
            >
              <Send className="h-3.5 w-3.5" />
              <span>Send</span>
            </button>
          </form>

          {/* Compact context-aware Suggested Prompts integrated inside Onee Companion */}
          <div className="flex flex-col gap-1.5 border-t border-line/70 pt-2.5 dark:border-line-dark/70">
            <div className="flex items-center justify-between gap-2 px-0.5">
              <div className="flex items-center gap-1.5 text-[10px] font-medium text-ink-secondary dark:text-slate-400">
                <Sparkles className="h-3 w-3 text-accent-500" aria-hidden="true" />
                <span>
                  {followUpPrompts === null
                    ? 'Suggested prompts'
                    : 'Suggested follow-ups'}
                </span>
                <span className="hidden opacity-70 sm:inline">
                  · Updates with conversation context
                </span>
              </div>
              {followUpPrompts !== null && (
                <button
                  type="button"
                  onClick={() => setFollowUpPrompts(null)}
                  className="text-[10px] font-medium text-accent-600 hover:underline dark:text-accent-300"
                >
                  Reset
                </button>
              )}
            </div>
            <div className="flex flex-wrap gap-1.5">
              {activePrompts.map((prompt) => (
                <button
                  key={prompt}
                  type="button"
                  disabled={chatMutation.isPending}
                  onClick={() => sendMessage(prompt)}
                  className="animate-panel-open btn-press inline-flex items-center gap-1 rounded-full border border-line/80 bg-surface-muted/80 px-2.5 py-1 text-[11px] font-medium text-ink transition-all hover:border-accent-400 hover:bg-accent-50 disabled:opacity-50 dark:border-line-dark dark:bg-surface-dark-muted/80 dark:text-slate-200 dark:hover:bg-accent-700/20"
                >
                  <span>{prompt}</span>
                </button>
              ))}
            </div>
          </div>
          </div>
        </OneeAvatarStage>
      </div>
    </div>
  );
}

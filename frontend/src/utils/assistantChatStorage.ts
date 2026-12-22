/**
 * Multi-conversation persistent chat storage for AntBox Assistant.
 * Adapted from AttentionIsAllYouNeed's chatStorage.ts architecture.
 */

import type { AssistantChatResponse } from '../api/types';

export interface ChatTurn {
  id: string;
  role: 'user' | 'assistant';
  text?: string;
  response?: AssistantChatResponse;
  error?: string;
  failedQuery?: string;
  confirmedActionDone?: boolean;
  timestamp: number;
}

export interface AssistantConversation {
  id: string;
  title: string;
  createdAt: number;
  updatedAt: number;
  turns: ChatTurn[];
}

export interface AssistantChatStore {
  activeConversationId: string;
  conversations: AssistantConversation[];
}

export const ASSISTANT_CHAT_STORAGE_KEY = 'antbox_assistant_chat_store_v1';

export const GREETING_TEXT = `Hello! I'm AntBox Assistant.

I can help you understand candidate profiles, interpret partner requirements, generate evidence-based shortlists and review incoming messages.

All recruitment decisions remain governed by the verified screening rules.`;

function generateId(): string {
  return `conv-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

export function deriveConversationTitle(turns: ChatTurn[]): string {
  const firstUser = turns.find((t) => t.role === 'user' && t.text?.trim());
  if (!firstUser?.text) return 'New Conversation';
  const trimmed = firstUser.text.trim();
  return trimmed.length <= 48 ? trimmed : `${trimmed.slice(0, 45).trimEnd()}…`;
}

export function formatRelativeTime(timestamp: number): string {
  const diffSec = Math.max(0, Math.floor((Date.now() - timestamp) / 1000));
  if (diffSec < 60) return 'Just now';
  const diffMin = Math.floor(diffSec / 60);
  if (diffMin < 60) return `${diffMin}m ago`;
  const diffHr = Math.floor(diffMin / 60);
  if (diffHr < 24) return `${diffHr}h ago`;
  const diffDay = Math.floor(diffHr / 24);
  if (diffDay < 7) return `${diffDay}d ago`;
  return new Date(timestamp).toLocaleDateString('en-US', { month: 'short', day: 'numeric' });
}

export function createDefaultGreetingTurn(): ChatTurn {
  return {
    id: `greeting-${Date.now()}`,
    role: 'assistant',
    text: GREETING_TEXT,
    timestamp: Date.now(),
  };
}

export function createNewConversation(): AssistantConversation {
  const now = Date.now();
  return {
    id: generateId(),
    title: 'New Conversation',
    createdAt: now,
    updatedAt: now,
    turns: [createDefaultGreetingTurn()],
  };
}

function isValidTurn(t: unknown): t is ChatTurn {
  if (!t || typeof t !== 'object') return false;
  const obj = t as Record<string, unknown>;
  return (
    typeof obj.id === 'string' &&
    (obj.role === 'user' || obj.role === 'assistant')
  );
}

function isValidConversation(c: unknown): c is AssistantConversation {
  if (!c || typeof c !== 'object') return false;
  const obj = c as Record<string, unknown>;
  return (
    typeof obj.id === 'string' &&
    typeof obj.title === 'string' &&
    typeof obj.createdAt === 'number' &&
    typeof obj.updatedAt === 'number' &&
    Array.isArray(obj.turns)
  );
}

export function loadAssistantChatStore(): AssistantChatStore {
  if (typeof window === 'undefined' || !window.localStorage) {
    const conv = createNewConversation();
    return { activeConversationId: conv.id, conversations: [conv] };
  }

  try {
    const raw = window.localStorage.getItem(ASSISTANT_CHAT_STORAGE_KEY);
    if (!raw) {
      const conv = createNewConversation();
      return { activeConversationId: conv.id, conversations: [conv] };
    }
    const parsed = JSON.parse(raw);
    if (
      !parsed ||
      typeof parsed !== 'object' ||
      !Array.isArray(parsed.conversations) ||
      typeof parsed.activeConversationId !== 'string'
    ) {
      const conv = createNewConversation();
      return { activeConversationId: conv.id, conversations: [conv] };
    }

    const validConvs: AssistantConversation[] = parsed.conversations
      .filter(isValidConversation)
      .map((c: AssistantConversation) => ({
        ...c,
        turns: c.turns.filter(isValidTurn),
      }))
      .filter((c: AssistantConversation) => c.turns.length > 0);

    if (validConvs.length === 0) {
      const conv = createNewConversation();
      return { activeConversationId: conv.id, conversations: [conv] };
    }

    const activeExists = validConvs.some((c) => c.id === parsed.activeConversationId);
    return {
      activeConversationId: activeExists ? parsed.activeConversationId : validConvs[0].id,
      conversations: validConvs,
    };
  } catch {
    const conv = createNewConversation();
    return { activeConversationId: conv.id, conversations: [conv] };
  }
}

export function saveAssistantChatStore(store: AssistantChatStore): void {
  if (typeof window === 'undefined' || !window.localStorage) return;
  try {
    window.localStorage.setItem(ASSISTANT_CHAT_STORAGE_KEY, JSON.stringify(store));
  } catch {
    // Ignore storage quota or restricted-mode errors.
  }
}

export function clearAssistantChatHistory(): void {
  if (typeof window === 'undefined' || !window.localStorage) return;
  try {
    window.localStorage.removeItem(ASSISTANT_CHAT_STORAGE_KEY);
  } catch {
    // Ignore storage errors.
  }
}

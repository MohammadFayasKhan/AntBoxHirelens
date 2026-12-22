/*
 * client.ts
 * Typed HTTP wrapper around the FastAPI `/api/v1` endpoints.
 * Keeps fetch error handling, JSON parsing, and endpoint paths in one place so every
 * dashboard section and assistant call shares the same backend contract.
 */
import type {
  AssistantChatRequest,
  AssistantChatResponse,
  AuthUser,
  CandidateDetail,
  CandidateListItem,
  DashboardSummary,
  EvalReport,
  InboxMessageItem,
  LoginResponse,
  ProviderStatusResponse,
  RequirementItem,
  ReviewQueueItem,
  ShortlistRunDetail,
  ShortlistRunSummary,
  SystemStatusResponse,
  TelemetrySummary,
  TracesResponse,
  VoiceHealthResponse,
  VoiceTranscriptionResponse,
} from './types';

const TOKEN_STORAGE_KEY = 'antbox_session_token';

export function getStoredToken(): string | null {
  try {
    return localStorage.getItem(TOKEN_STORAGE_KEY);
  } catch {
    return null;
  }
}

export function setStoredToken(token: string | null): void {
  try {
    if (token) {
      localStorage.setItem(TOKEN_STORAGE_KEY, token);
    } else {
      localStorage.removeItem(TOKEN_STORAGE_KEY);
    }
  } catch {
    // Ignore storage unavailability in restricted browser contexts.
  }
}

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string
  ) {
    super(message);
    this.name = 'ApiError';
  }
}

async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const token = getStoredToken();
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    ...((init?.headers as Record<string, string>) || {}),
  };
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }

  const res = await fetch(path, { ...init, headers });
  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const errBody = await res.json();
      detail = errBody.detail || errBody.error_message || detail;
    } catch {
      // Keep default status message.
    }
    throw new ApiError(res.status, detail);
  }
  return (await res.json()) as T;
}

export const api = {
  login: (email: string, password: string) =>
    apiFetch<LoginResponse>('/api/v1/auth/login', {
      method: 'POST',
      body: JSON.stringify({ email, password }),
    }),
  logout: () => apiFetch<{ revoked: boolean }>('/api/v1/auth/logout', { method: 'POST' }),
  me: () => apiFetch<AuthUser>('/api/v1/auth/me'),

  dashboardSummary: (requirementId?: string) => {
    const q = requirementId ? `?requirement_id=${encodeURIComponent(requirementId)}` : '';
    return apiFetch<DashboardSummary>(`/api/v1/dashboard/summary${q}`);
  },

  listCandidates: (params: {
    search?: string;
    batch?: string;
    location?: string;
    needs_review?: string;
    sort_by?: string;
    sort_dir?: string;
  }) => {
    const q = new URLSearchParams();
    if (params.search) q.set('search', params.search);
    if (params.batch) q.set('batch', params.batch);
    if (params.location) q.set('location', params.location);
    if (params.needs_review) q.set('needs_review', params.needs_review);
    if (params.sort_by) q.set('sort_by', params.sort_by);
    if (params.sort_dir) q.set('sort_dir', params.sort_dir);
    return apiFetch<{
      items: CandidateListItem[];
      total: number;
      available_batches: number[];
      available_locations: string[];
      synthetic_demo: boolean;
    }>(`/api/v1/candidates?${q.toString()}`);
  },
  getCandidate: (id: string) => apiFetch<CandidateDetail>(`/api/v1/candidates/${id}`),

  listRequirements: () => apiFetch<{ items: RequirementItem[] }>('/api/v1/requirements'),
  parseRequirement: (requirement_text: string) =>
    apiFetch<RequirementItem>('/api/v1/requirements/parse', {
      method: 'POST',
      body: JSON.stringify({ requirement_text }),
    }),

  listShortlists: () => apiFetch<{ items: ShortlistRunSummary[] }>('/api/v1/shortlists'),
  getShortlist: (runId: string) => apiFetch<ShortlistRunDetail>(`/api/v1/shortlists/${runId}`),
  runShortlist: (payload: { requirement_id?: string; requirement_text?: string }) =>
    apiFetch<{ status: string; run_id: string; clarifying_question?: string | null }>(
      '/api/v1/shortlists/run',
      { method: 'POST', body: JSON.stringify(payload) }
    ),

  listReviewQueue: (reasonFilter = '', severity = '') => {
    const q = new URLSearchParams();
    if (reasonFilter) q.set('reason_filter', reasonFilter);
    if (severity) q.set('severity', severity);
    return apiFetch<{ items: ReviewQueueItem[]; available_reasons: string[] }>(
      `/api/v1/review-queue?${q.toString()}`
    );
  },
  submitReviewDecision: (
    candidateId: string,
    payload: {
      decision: 'approve_verified' | 'reject_flagged' | 'request_clarification';
      explanation: string;
      confirmed_cgpa?: number | null;
    }
  ) =>
    apiFetch(`/api/v1/review-queue/${candidateId}/decisions`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  listInboxMessages: (params: { category?: string; channel?: string; handoff_only?: string }) => {
    const q = new URLSearchParams();
    if (params.category) q.set('category', params.category);
    if (params.channel) q.set('channel', params.channel);
    if (params.handoff_only) q.set('handoff_only', params.handoff_only);
    return apiFetch<{ items: InboxMessageItem[]; categories: string[] }>(
      `/api/v1/inbox/messages?${q.toString()}`
    );
  },
  saveInboxDraft: (messageId: string, draft_text: string) =>
    apiFetch<{
      message_id: string;
      safety_checks_passed: boolean;
      blocked_reasons: string[];
      auto_sent: boolean;
    }>(`/api/v1/inbox/messages/${messageId}/draft`, {
      method: 'PUT',
      body: JSON.stringify({ draft_text }),
    }),
  markInboxDraftReviewed: (messageId: string) =>
    apiFetch<{
      message_id: string;
      reviewed: boolean;
      reviewed_by: string;
      reviewed_at: string;
      auto_sent: boolean;
    }>(`/api/v1/inbox/messages/${messageId}/reviewed`, { method: 'POST' }),

  latestEvaluation: () => apiFetch<EvalReport>('/api/v1/evaluations/latest'),
  runEvaluation: () => apiFetch<EvalReport>('/api/v1/evaluations/run', { method: 'POST' }),

  providerHealth: () => apiFetch<ProviderStatusResponse>('/api/v1/ai/providers/health'),
  aiTelemetry: () => apiFetch<TelemetrySummary>('/api/v1/ai/telemetry'),
  updateAiSettings: (payload: {
    llm_provider_mode: 'gemini' | 'groq' | 'auto' | 'mock';
    llm_primary_provider: 'gemini' | 'groq';
    llm_secondary_provider: 'gemini' | 'groq' | 'none';
    llm_offline_fallback: boolean;
    gemini_model: string;
    groq_model: string;
    llm_max_retries: number;
  }) =>
    apiFetch<{ saved: boolean; health: ProviderStatusResponse }>('/api/v1/ai/settings', {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),

  systemStatus: () => apiFetch<SystemStatusResponse>('/api/v1/system/status'),
  listTraces: (limit = 30) => apiFetch<TracesResponse>(`/api/v1/traces?limit=${limit}`),
  assistantChat: (payload: AssistantChatRequest) =>
    apiFetch<AssistantChatResponse>('/api/v1/assistant/chat', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  voiceHealth: () => apiFetch<VoiceHealthResponse>('/api/v1/voice/health'),
  voiceTranscribeJson: (payload: {
    audio_base64: string;
    content_type?: string;
    filename?: string;
  }) =>
    apiFetch<VoiceTranscriptionResponse>('/api/v1/voice/transcribe-json', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  voiceSpeak: async (
    payload: {
      text: string;
      voice?: string;
      response_format?: string;
      naturalize?: boolean;
      user_query?: string;
    },
    signal?: AbortSignal
  ): Promise<ArrayBuffer> => {
    const token = getStoredToken();
    const headers: Record<string, string> = { 'Content-Type': 'application/json' };
    if (token) {
      headers.Authorization = `Bearer ${token}`;
    }
    const res = await fetch('/api/v1/voice/speak', {
      method: 'POST',
      headers,
      body: JSON.stringify({ response_format: 'wav', naturalize: true, ...payload }),
      signal,
    });
    if (!res.ok) {
      let detail = `Voice synthesis failed (${res.status})`;
      try {
        const errBody = await res.json();
        detail = errBody.detail || errBody.error_message || detail;
      } catch {
        // Keep default status message.
      }
      throw new ApiError(res.status, detail);
    }
    return await res.arrayBuffer();
  },
};

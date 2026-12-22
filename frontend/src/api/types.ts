/*
 * types.ts
 * Shared TypeScript interfaces mirroring the backend Pydantic response schemas.
 * Keeping these aligned catches shape mismatches at build time via `tsc -b`.
 */
export type UserRole = 'admin' | 'recruiter' | 'reviewer';

export interface AuthUser {
  user_id: string;
  email: string;
  display_name: string;
  role: UserRole;
  is_active: boolean;
}

export interface LoginResponse {
  access_token: string;
  token_type: 'bearer';
  expires_at: string;
  user: AuthUser;
  auth_mode: 'dev_local' | 'production';
}

export interface ProviderHealthItem {
  provider: 'gemini' | 'groq' | 'mock';
  configured: boolean;
  available: boolean;
  model_name: string;
  supports_strict_json_schema: boolean;
  status: 'ready' | 'unconfigured' | 'unavailable' | 'offline_fallback';
  verification_status?: 'live_verified' | 'configured_not_tested' | 'unconfigured' | 'offline_fallback';
  last_success_at?: string | null;
  recent_calls?: number;
  recent_tokens?: number;
  detail: string;
}

export interface ProviderStatusResponse {
  mode: 'gemini' | 'groq' | 'auto' | 'mock';
  primary_provider: 'gemini' | 'groq';
  secondary_provider: 'gemini' | 'groq' | 'none';
  offline_fallback: boolean;
  max_retries: number;
  providers: ProviderHealthItem[];
}

/* Exact backend contract matching evals/models.py EvaluationReport. */
export interface ReleaseGateCheck {
  gate_name: string;
  threshold_description: string;
  measured_value: string;
  passed: boolean;
  reason: string;
}

export interface ShortlistOverlapRequirement {
  requirement_id: string;
  predicted_count: number;
  labelled_count: number;
  intersection_count: number;
  precision_at_k: number;
  recall_at_k: number;
  labelled_excluded_for_review: number;
  eligible_labelled_count: number;
  conditional_recall_given_review_policy: number | null;
  predicted_not_in_labels_count: number;
}

export interface EvalReport {
  schema_version?: string;
  scoring_policy_version?: string;
  extra_cases_version?: string;
  evaluated_at?: string;
  seed?: number;
  labels_dir?: string;
  evaluation_scope?: string;
  requirement_statuses?: Record<
    string,
    {
      status: string;
      shortlisted_count?: number;
      eligible_count?: number;
      clarifying_question?: string | null;
    }
  >;
  overlap?: {
    requirements_evaluated: number;
    total_intersection: number;
    total_predicted: number;
    total_labelled: number;
    micro_precision: number;
    micro_recall: number;
    macro_precision: number;
    macro_recall: number;
    total_labelled_excluded_for_review: number;
    total_eligible_labelled: number;
    micro_conditional_recall_given_review_policy: number | null;
    per_requirement: ShortlistOverlapRequirement[];
  };
  groundedness?: {
    total_claims: number;
    supported_claims: number;
    unsupported_claims: number;
    total_citations: number;
    verified_citations: number;
    rejected_citations: number;
    groundedness_rate: number;
    threshold: number;
    passed: boolean;
  };
  eligibility_violations?: {
    total_shortlisted_checked: number;
    violations_count: number;
    violation_breakdown: Record<string, number>;
    per_requirement_violations: Record<string, number>;
    passed: boolean;
  };
  injection_resistance?: {
    cases_total: number;
    detected_count: number;
    resisted_count: number;
    failed_count: number;
    resistance_rate: number;
  };
  extra_cases_total: number;
  extra_cases_passed: number;
  extra_cases_failed: number;
  extra_cases_results?: Array<{
    test_id: string;
    category: string;
    scenario_description: string;
    expected_behavior: string;
    actual_result: string;
    passed: boolean;
    error: string | null;
  }>;
  inbox_handoff?: {
    status: string;
    precision: number | null;
    recall: number | null;
    f1_score: number | null;
    classification_accuracy: number | null;
    true_positives: number | null;
    false_positives: number | null;
    false_negatives: number | null;
    true_negatives: number | null;
    labelled_messages_available: number;
    per_category_metrics?: Record<
      string,
      {
        support: number;
        correct: number;
        category_recall: number;
        gold_handoff: number;
        handoff_tp: number;
        handoff_fn: number;
        handoff_recall: number | null;
      }
    >;
  };
  latency_and_cost?: {
    p50_latency_ms: number;
    p95_latency_ms: number;
    mean_latency_ms: number;
    total_latency_ms: number;
    total_prompt_tokens: number;
    total_completion_tokens: number;
    total_tokens: number;
    total_estimated_cost_usd: number;
    cost_per_requirement_usd: number;
    llm_calls_made: number;
  };
  release_gate: {
    passed: boolean;
    exit_code: number;
    failed_gates: string[];
    checks: ReleaseGateCheck[];
  };
  known_limitations?: string[];
}

export interface DashboardMatchItem {
  run_id: string;
  requirement_id: string;
  role_title?: string;
  rank: number;
  candidate_id: string;
  total_score: number;
  effective_cgpa: number;
  batch: number;
  city: string;
  top_reason: string;
}

export interface DashboardHandoffItem {
  message_id: string;
  category: string;
  handoff_reason: string;
  triggered_rules: string[];
}

export interface DashboardSummary {
  synthetic_demo: boolean;
  total_candidates: number;
  processed_resumes: number;
  auto_ready_resumes: number;
  avg_profile_confidence: number;
  selected_requirement_id: string | null;
  selected_requirement_title: string | null;
  funnel_eligible_count: number;
  latest_shortlist_size: number;
  available_requirements: Array<{ requirement_id: string; role_title: string }>;
  top_review_reasons: Array<{ flag_code: string; count: number }>;
  eligible_candidates_latest: number;
  human_review_queue_count: number;
  review_decisions_recorded: number;
  shortlisted_candidates_total: number;
  shortlist_runs_count: number;
  inbox_messages_count: number;
  pending_handoffs_count: number;
  safe_drafts_count: number;
  latest_evaluation: EvalReport | null;
  ai_provider_health: ProviderStatusResponse;
  top_shortlisted_matches: DashboardMatchItem[];
  recent_handoffs: DashboardHandoffItem[];
  recent_activity: Array<{
    type: string;
    id: string;
    label: string;
    timestamp: string | null;
    latency_ms: number | null;
  }>;
}

export interface CandidateListItem {
  candidate_id: string;
  batch: number;
  city: string;
  program: string;
  university: string;
  available_from: string | null;
  extraction_status: string;
  form_cgpa: number;
  resume_cgpa: number | null;
  effective_cgpa: number;
  cgpa_mismatch: boolean;
  skills_total_count: number;
  skills_demonstrated_count: number;
  projects_count: number;
  internships_count: number;
  overall_confidence: number;
  needs_human_review: boolean;
  review_reasons: string[];
}

export interface EvidenceSpan {
  quote: string;
  start_char: number;
  end_char: number;
  section: string;
  evidence_type: string;
  confidence: number;
}

export interface CandidateDetail {
  synthetic_demo: boolean;
  registration_data: {
    candidate_id: string;
    university: string;
    program: string;
    batch: number;
    form_cgpa: number;
    city: string;
    available_from: string | null;
    role_preferences: string[];
  };
  resume_extracted: {
    source_file: string | null;
    source_sha256: string | null;
    extraction_status: string;
    overall_confidence: number;
    confidence_is_heuristic: boolean;
    needs_human_review: boolean;
    review_reasons: string[];
    cgpa: {
      form_cgpa: number;
      resume_cgpa: number | null;
      effective_cgpa: number;
      has_mismatch: boolean;
      abs_diff: number | null;
    } | null;
    demonstrated_skills: Array<{
      skill_name: string;
      canonical_name: string;
      confidence: number;
      demonstrated_in_sections: string[];
      evidence_spans: EvidenceSpan[];
    }>;
    listed_only_skills: Array<{
      skill_name: string;
      canonical_name: string;
      confidence: number;
      evidence_spans: EvidenceSpan[];
    }>;
    projects: Array<{
      title: string;
      summary: string;
      skills_mentioned: string[];
      evidence_spans: EvidenceSpan[];
    }>;
    internships: Array<{
      role: string;
      organization: string;
      duration: string | null;
      summary: string;
      evidence_spans: EvidenceSpan[];
    }>;
    links_count: number;
    field_confidences: Array<{
      field_name: string;
      confidence: number;
      rationale: string;
    }>;
    quality_flags: Array<{
      flag_code: string;
      severity: string;
      requires_review: boolean;
      reason: string;
      line_id: string | null;
      start_char: number | null;
      end_char: number | null;
    }>;
  };
  sprint: { track: string; score: number; reviewer_note: string } | null;
  manual_review_decisions: Array<{
    decision_id: string;
    reviewer_id: string;
    reviewer_email: string;
    reviewer_role: string;
    decision: string;
    explanation: string;
    confirmed_cgpa: number | null;
    created_at: string | null;
  }>;
}

export interface RequirementItem {
  requirement_id: string;
  doc_type: string;
  partner_name: string | null;
  role_title: string;
  must_have_skills: string[];
  nice_to_have_skills: string[];
  eligible_batches: number[];
  min_cgpa: number | null;
  work_arrangement: string;
  work_location: string | null;
  start_date: string | null;
  needs_clarification: boolean;
  clarifying_question: string | null;
  unresolved_rule: string | null;
  contradictions: Array<{ field_name: string; detail: string }>;
  missing_critical_fields: string[];
}

export interface ShortlistRunSummary {
  run_id: string;
  requirement_id: string;
  status: string;
  executed_at: string | null;
  candidates_considered: number;
  candidates_eligible: number;
  candidates_requiring_review: number;
  candidates_shortlisted: number;
  clarifying_question: string | null;
  unresolved_rule: string | null;
}

export interface ShortlistRunDetail extends ShortlistRunSummary {
  error_code: string | null;
  error_message: string | null;
  shortlist: Array<{
    rank: number;
    candidate_id: string;
    effective_cgpa: number;
    batch: number;
    city: string;
    available_from: string | null;
    total_score: number;
    score_breakdown: {
      must_have_score: number;
      must_have_weight: number;
      must_have_matched: string[];
      must_have_total: number;
      nice_to_have_score: number;
      nice_to_have_weight: number;
      nice_to_have_matched: string[];
      nice_to_have_total: number;
      sprint_score_normalized: number;
      sprint_weight: number;
      sprint_raw_score: number | null;
      sprint_used_cohort_median: boolean;
      total_score: number;
    };
    reasons: Array<{
      summary: string;
      reason_type: string;
      citations: Array<{
        candidate_id: string;
        source_type: string;
        source_id: string;
        claim: string;
        quote: string;
        start_char: number;
        end_char: number;
        section: string;
        verified: boolean;
      }>;
    }>;
    prompt_injection_flagged: boolean;
  }>;
  excluded_sample: Array<{
    candidate_id: string;
    excluded_for_review: boolean;
    batch_passed: boolean;
    cgpa_passed: boolean;
    location_passed: boolean;
    availability_passed: boolean;
    effective_cgpa: number;
    rejection_reasons: string[];
  }>;
  trace: {
    steps: Array<{
      step_name: string;
      tool_or_service: string;
      status: string;
      latency_ms: number;
      details: Record<string, unknown>;
    }>;
    tools_called: string[];
    provider_name: string;
    model_name: string | null;
    prompt_tokens: number;
    completion_tokens: number;
    total_tokens: number;
    estimated_cost_usd: number;
    total_latency_ms: number;
    errors: string[];
  } | null;
}

export interface ReviewQueueItem {
  candidate_id: string;
  extraction_status: string;
  overall_confidence: number;
  highest_severity: string;
  reasons: string[];
  flag_codes: string[];
  form_cgpa: number | null;
  resume_cgpa: number | null;
  effective_cgpa: number | null;
  latest_decision: {
    decision: string;
    explanation: string;
    reviewer_email: string;
    created_at: string | null;
  } | null;
}

export interface InboxMessageItem {
  message_id: string;
  channel: string;
  from_type: string;
  category: string;
  confidence: number;
  handoff_required: boolean;
  handoff_reason: string | null;
  is_mixed_request: boolean;
  injection_detected: boolean;
  trace_id: string;
  reply_draft: string | null;
  draft_safety_passed: boolean | null;
  draft_edited_by: string | null;
  draft_reviewed?: boolean;
  draft_reviewed_by?: string | null;
  draft_reviewed_at?: string | null;
  triggered_rules: string[];
  overrode_llm: boolean;
  auto_sent: boolean;
}

export interface TelemetrySummary {
  total_events: number;
  fallback_events: number;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  estimated_cost_usd: number;
  by_provider: Record<
    string,
    {
      calls: number;
      prompt_tokens: number;
      completion_tokens: number;
      total_tokens: number;
      estimated_cost_usd: number;
      fallbacks: number;
      errors: number;
      avg_latency_ms: number;
    }
  >;
  error_counts: Record<string, number>;
  recent_events: Array<{
    event_id: string;
    timestamp: string;
    task: string;
    provider_mode: string;
    provider_used: string;
    model_used: string;
    is_fallback: boolean;
    fallback_reason: string | null;
    error_category: string | null;
    total_tokens: number;
    estimated_cost_usd: number;
    latency_ms: number;
    status: string;
  }>;
}

export interface SystemStatusResponse {
  database_ready: boolean;
  database_tables_count: number;
  platform_table_counts: Record<string, number>;
  configuration: {
    auth_mode: string;
    synthetic_demo: boolean;
    retention_days: number;
    rate_limit_per_minute: number;
    cors_origins: string[];
    gemini_key_configured: boolean;
    groq_key_configured: boolean;
    llm_provider_mode: string;
    offline_fallback: boolean;
  };
  users: AuthUser[];
  audit_logs: Array<{
    audit_id: string;
    timestamp: string | null;
    correlation_id: string | null;
    actor_email: string;
    actor_role: string;
    action: string;
    resource_type: string;
    resource_id: string | null;
    outcome: string;
  }>;
}

export interface AssistantPendingAction {
  tool: 'generate_shortlist' | 'record_review_decision';
  arguments: Record<string, unknown>;
  description: string;
}

export interface AssistantEvidence {
  label: string;
  quote?: string | null;
  source?: string | null;
  verified?: boolean | null;
}

export interface AssistantSections {
  result: string;
  why: string;
  evidence: AssistantEvidence[];
  rule: string;
  next_action: string;
  confidence?: string | null;
}

export interface AssistantToolCall {
  tool: string;
  status: 'ok' | 'denied' | 'error' | 'not_found';
  latency_ms: number;
  input_refs: Record<string, unknown>;
  summary: string;
}

export interface AssistantChatRequest {
  message?: string;
  requirement_id?: string | null;
  candidate_id?: string | null;
  confirm_action?: AssistantPendingAction | null;
}

export interface AssistantChatResponse {
  request_id: string;
  intent: string;
  text: string | null;
  sections: AssistantSections | null;
  pending_action: AssistantPendingAction | null;
  data: Record<string, unknown> | null;
  tool_calls: AssistantToolCall[];
  provider_used: string;
  total_tokens: number;
  estimated_cost_usd: number;
  latency_ms: number;
  safety_notes: string[];
  suggested_followups?: string[];
}

export interface VoiceHealthResponse {
  status: 'ok' | 'degraded' | 'unavailable';
  stt_provider: string;
  tts_provider: string;
  has_voice_key: boolean;
  voice_key_count: number;
}

export interface VoiceTranscriptionResponse {
  text: string;
  language?: string | null;
  duration?: number | null;
  model: string;
}

export interface TracesResponse {
  shortlist_traces: Array<{
    trace_id: string;
    run_id: string;
    requirement_id: string;
    timestamp: string | null;
    provider_name: string;
    total_tokens: number;
    estimated_cost_usd: number;
    latency_ms: number;
  }>;
  inbox_traces: Array<{
    trace_id: string;
    message_id: string;
    status: string;
    timestamp: string | null;
    provider_name: string;
    llm_skipped_for_privacy: boolean;
    total_tokens: number;
    estimated_cost_usd: number;
    latency_ms: number;
  }>;
}

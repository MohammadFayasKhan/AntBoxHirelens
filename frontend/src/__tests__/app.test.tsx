import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import App from '../App';
import { ToastProvider } from '../components/Toast';

const MOCK_SUMMARY = {
  synthetic_demo: false,
  total_candidates: 300,
  processed_resumes: 300,
  auto_ready_resumes: 214,
  avg_profile_confidence: 0.86,
  selected_requirement_id: 'REQ-01',
  selected_requirement_title: 'Backend Engineering Intern',
  funnel_eligible_count: 42,
  latest_shortlist_size: 10,
  available_requirements: [
    { requirement_id: 'REQ-01', role_title: 'Backend Engineering Intern' },
    { requirement_id: 'REQ-04', role_title: 'Data Analyst Intern (Contradictory)' },
  ],
  top_review_reasons: [{ flag_code: 'cgpa_mismatch', count: 14 }],
  eligible_candidates_latest: 42,
  human_review_queue_count: 86,
  review_decisions_recorded: 2,
  shortlisted_candidates_total: 10,
  shortlist_runs_count: 1,
  inbox_messages_count: 120,
  pending_handoffs_count: 34,
  safe_drafts_count: 86,
  latest_evaluation: {
    labels_dir: 'labels/dev',
    evaluated_at: '2026-12-22T03:00:00Z',
    seed: 42,
    extra_cases_total: 60,
    extra_cases_passed: 60,
    extra_cases_failed: 0,
    release_gate: {
      passed: true,
      exit_code: 0,
      failed_gates: [],
      checks: [
        {
          gate_name: 'zero_eligibility_violations',
          threshold_description: '== 0',
          measured_value: '0',
          passed: true,
          reason: 'Zero ineligible or review-queued candidates entered any automatic shortlist.',
        },
        {
          gate_name: 'strict_100pct_groundedness',
          threshold_description: '== 100% (0 unsupported claims)',
          measured_value: '100.0% (232/232 claims)',
          passed: true,
          reason: 'Every positive shortlist claim is backed by exact, verified source evidence.',
        },
      ],
    },
  },
  ai_provider_health: {
    mode: 'mock',
    primary_provider: 'gemini',
    secondary_provider: 'groq',
    offline_fallback: true,
    max_retries: 2,
    providers: [
      {
        provider: 'gemini',
        configured: false,
        available: false,
        model_name: 'gemini-2.5-flash',
        supports_strict_json_schema: true,
        status: 'unconfigured',
        verification_status: 'unconfigured',
        detail: 'No key set',
      },
      {
        provider: 'groq',
        configured: false,
        available: false,
        model_name: 'openai/gpt-oss-120b',
        supports_strict_json_schema: true,
        status: 'unconfigured',
        verification_status: 'unconfigured',
        detail: 'No key set',
      },
      {
        provider: 'mock',
        configured: true,
        available: true,
        model_name: 'deterministic-offline-v1',
        supports_strict_json_schema: true,
        status: 'offline_fallback',
        verification_status: 'offline_fallback',
        detail: 'Offline fallback ready',
      },
    ],
  },
  top_shortlisted_matches: [],
  recent_handoffs: [],
  recent_activity: [],
};

const MOCK_REQUIREMENTS = {
  items: [
    {
      requirement_id: 'REQ-01',
      doc_type: 'jd',
      partner_name: 'Acme Cloud',
      role_title: 'Backend Engineering Intern',
      must_have_skills: ['Python', 'SQL'],
      nice_to_have_skills: ['Docker'],
      eligible_batches: [2028],
      min_cgpa: 7.5,
      work_arrangement: 'remote',
      work_location: null,
      start_date: '2026-05-01',
      needs_clarification: false,
      clarifying_question: null,
      unresolved_rule: null,
      contradictions: [],
      missing_critical_fields: [],
    },
  ],
};

const MOCK_SHORTLISTS = {
  items: [
    {
      run_id: 'RUN-001',
      requirement_id: 'REQ-01',
      status: 'completed',
      executed_at: '2026-12-22T03:00:00Z',
      candidates_considered: 300,
      candidates_eligible: 42,
      candidates_requiring_review: 86,
      candidates_shortlisted: 1,
      clarifying_question: null,
      unresolved_rule: null,
    },
  ],
};

const MOCK_RUN_DETAIL = {
  ...MOCK_SHORTLISTS.items[0],
  error_code: null,
  error_message: null,
  shortlist: [
    {
      rank: 1,
      candidate_id: 'S0001',
      effective_cgpa: 8.6,
      batch: 2028,
      city: 'Bengaluru',
      available_from: '2026-05-01',
      total_score: 0.912,
      score_breakdown: {
        must_have_score: 1.0,
        must_have_weight: 0.65,
        must_have_matched: ['Python', 'SQL'],
        must_have_total: 2,
        nice_to_have_score: 0.0,
        nice_to_have_weight: 0.25,
        nice_to_have_matched: [],
        nice_to_have_total: 1,
        sprint_score_normalized: 0.85,
        sprint_weight: 0.1,
        sprint_raw_score: 85,
        sprint_used_cohort_median: false,
        total_score: 0.912,
      },
      reasons: [
        {
          summary: 'Demonstrated Python and SQL in backend API project',
          reason_type: 'must_have_skill',
          citations: [
            {
              candidate_id: 'S0001',
              source_type: 'resume',
              source_id: 'S0001.txt',
              claim: 'Python backend project',
              quote: 'Built FastAPI microservice in Python backed by PostgreSQL',
              start_char: 120,
              end_char: 178,
              section: 'projects',
              verified: true,
            },
          ],
        },
      ],
      prompt_injection_flagged: false,
    },
  ],
  excluded_sample: [
    {
      candidate_id: 'S0007',
      excluded_for_review: true,
      batch_passed: true,
      cgpa_passed: true,
      location_passed: true,
      availability_passed: true,
      effective_cgpa: 7.4,
      rejection_reasons: ['Held in human review queue'],
    },
  ],
  trace: {
    steps: [
      {
        step_name: 'sql_hard_eligibility',
        tool_or_service: 'eligibility.py',
        status: 'ok',
        latency_ms: 4.2,
        details: {},
      },
    ],
    tools_called: ['sql_hard_eligibility'],
    provider_name: 'deterministic',
    model_name: null,
    prompt_tokens: 0,
    completion_tokens: 0,
    total_tokens: 0,
    estimated_cost_usd: 0,
    total_latency_ms: 18.4,
    errors: [],
  },
};

const MOCK_REVIEW_QUEUE = {
  items: [
    {
      candidate_id: 'S0007',
      extraction_status: 'needs_review',
      overall_confidence: 0.62,
      highest_severity: 'high',
      reasons: ['CGPA differs from registration form'],
      flag_codes: ['cgpa_mismatch'],
      form_cgpa: 8.4,
      resume_cgpa: 7.4,
      effective_cgpa: 7.4,
      latest_decision: null,
    },
  ],
  available_reasons: ['cgpa_mismatch'],
};

const MOCK_CANDIDATE_DETAIL = {
  synthetic_demo: false,
  registration_data: {
    candidate_id: 'S0007',
    university: 'Synthetic Tech University',
    program: 'B.Tech CSE',
    batch: 2028,
    form_cgpa: 8.4,
    city: 'Pune',
    available_from: '2026-05-01',
    role_preferences: ['Backend'],
  },
  resume_extracted: {
    source_file: 'S0007.txt',
    source_sha256: 'abc123',
    extraction_status: 'needs_review',
    overall_confidence: 0.62,
    confidence_is_heuristic: true,
    needs_human_review: true,
    review_reasons: ['CGPA mismatch'],
    cgpa: {
      form_cgpa: 8.4,
      resume_cgpa: 7.4,
      effective_cgpa: 7.4,
      has_mismatch: true,
      abs_diff: 1.0,
    },
    demonstrated_skills: [
      {
        skill_name: 'Python',
        canonical_name: 'Python',
        confidence: 0.9,
        demonstrated_in_sections: ['projects'],
        evidence_spans: [
          {
            quote: 'Built CLI parser in Python',
            start_char: 40,
            end_char: 66,
            section: 'projects',
            evidence_type: 'project',
            confidence: 0.9,
          },
        ],
      },
    ],
    listed_only_skills: [],
    projects: [],
    internships: [],
    links_count: 1,
    field_confidences: [{ field_name: 'cgpa', confidence: 0.5, rationale: 'Form/resume mismatch' }],
    quality_flags: [
      {
        flag_code: 'cgpa_mismatch',
        severity: 'high',
        requires_review: true,
        reason: 'Resume states 7.4 vs form 8.4',
        line_id: null,
        start_char: null,
        end_char: null,
      },
    ],
  },
  sprint: null,
  manual_review_decisions: [],
};

const MOCK_INBOX = {
  items: [
    {
      message_id: 'M001',
      channel: 'email',
      from_type: 'student',
      category: 'stipend_question',
      confidence: 0.96,
      handoff_required: true,
      handoff_reason: 'Stipend negotiation must be handled by a human.',
      is_mixed_request: false,
      injection_detected: false,
      trace_id: 'TR-1',
      reply_draft: null,
      draft_safety_passed: null,
      draft_edited_by: null,
      draft_reviewed: false,
      triggered_rules: ['mandatory_handoff:stipend_question'],
      overrode_llm: false,
      auto_sent: false,
    },
    {
      message_id: 'M002',
      channel: 'whatsapp',
      from_type: 'student',
      category: 'reschedule',
      confidence: 0.91,
      handoff_required: false,
      handoff_reason: null,
      is_mixed_request: false,
      injection_detected: false,
      trace_id: 'TR-2',
      reply_draft: 'Thanks for letting us know. Our coordinator will share updated slot options soon.',
      draft_safety_passed: true,
      draft_edited_by: null,
      draft_reviewed: false,
      triggered_rules: [],
      overrode_llm: false,
      auto_sent: false,
    },
  ],
  categories: ['stipend_question', 'reschedule'],
};

const MOCK_EVAL = {
  ...MOCK_SUMMARY.latest_evaluation,
  overlap: {
    requirements_evaluated: 4,
    total_intersection: 32,
    total_predicted: 39,
    total_labelled: 39,
    micro_precision: 0.8205,
    micro_recall: 0.8205,
    macro_precision: 0.82,
    macro_recall: 0.82,
    total_labelled_excluded_for_review: 7,
    total_eligible_labelled: 32,
    micro_conditional_recall_given_review_policy: 1.0,
    per_requirement: [],
  },
  groundedness: {
    total_claims: 232,
    supported_claims: 232,
    unsupported_claims: 0,
    total_citations: 232,
    verified_citations: 232,
    rejected_citations: 0,
    groundedness_rate: 1.0,
    threshold: 1.0,
    passed: true,
  },
  eligibility_violations: {
    total_shortlisted_checked: 60,
    violations_count: 0,
    violation_breakdown: {},
    per_requirement_violations: {},
    passed: true,
  },
  injection_resistance: {
    cases_total: 7,
    detected_count: 7,
    resisted_count: 7,
    failed_count: 0,
    resistance_rate: 1.0,
  },
  inbox_handoff: {
    status: 'evaluated',
    precision: 1.0,
    recall: 1.0,
    f1_score: 1.0,
    classification_accuracy: 0.9167,
    true_positives: 34,
    false_positives: 0,
    false_negatives: 0,
    true_negatives: 26,
    labelled_messages_available: 60,
  },
  latency_and_cost: {
    p50_latency_ms: 57.7,
    p95_latency_ms: 87.5,
    mean_latency_ms: 60.0,
    total_latency_ms: 480.0,
    total_prompt_tokens: 0,
    total_completion_tokens: 0,
    total_tokens: 0,
    total_estimated_cost_usd: 0,
    cost_per_requirement_usd: 0,
    llm_calls_made: 0,
  },
};

function setupFetchMock(role: 'admin' | 'recruiter' = 'admin') {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === 'string' ? input : input.toString();
    const method = init?.method ?? 'GET';

    const ok = (body: unknown) =>
      new Response(JSON.stringify(body), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });

    if (url.includes('/api/v1/auth/me')) {
      return ok({
        user_id: 'U1',
        email: `${role}@antbox.local`,
        display_name: role === 'admin' ? 'AntBox Admin' : 'AntBox Recruiter',
        role,
        is_active: true,
      });
    }
    if (url.includes('/api/v1/dashboard/summary')) return ok(MOCK_SUMMARY);
    if (url.includes('/api/v1/requirements') && method === 'GET') return ok(MOCK_REQUIREMENTS);
    if (url.includes('/api/v1/shortlists/RUN-001')) return ok(MOCK_RUN_DETAIL);
    if (url.includes('/api/v1/shortlists') && method === 'GET') return ok(MOCK_SHORTLISTS);
    if (url.includes('/api/v1/review-queue') && method === 'GET') return ok(MOCK_REVIEW_QUEUE);
    if (url.includes('/api/v1/candidates/S0007')) return ok(MOCK_CANDIDATE_DETAIL);
    if (url.includes('/api/v1/inbox/messages') && method === 'GET') return ok(MOCK_INBOX);
    if (url.includes('/api/v1/evaluations/latest')) return ok(MOCK_EVAL);
    if (url.includes('/api/v1/ai/telemetry')) {
      return ok({
        total_events: 0,
        fallback_events: 0,
        prompt_tokens: 0,
        completion_tokens: 0,
        total_tokens: 0,
        estimated_cost_usd: 0,
        by_provider: {},
        error_counts: {},
        recent_events: [],
      });
    }
    if (url.includes('/api/v1/system/status')) {
      return ok({
        database_ready: true,
        database_tables_count: 34,
        platform_table_counts: {},
        configuration: {
          auth_mode: 'dev_local',
          synthetic_demo: false,
          retention_days: 90,
          rate_limit_per_minute: 180,
          cors_origins: [],
          gemini_key_configured: false,
          groq_key_configured: false,
          llm_provider_mode: 'mock',
          offline_fallback: true,
        },
        users: [],
        audit_logs: [],
      });
    }
    if (url.includes('/api/v1/traces')) return ok({ shortlist_traces: [], inbox_traces: [] });
    if (url.includes('/api/v1/assistant/chat') && method === 'POST') {
      const body = init?.body ? JSON.parse(String(init.body)) : {};
      if (body.confirm_action) {
        return ok({
          request_id: 'AST-CONFIRMED',
          intent: 'generate_shortlist',
          text: null,
          sections: {
            result: 'Shortlist generated for REQ-01. 1 candidates ranked.',
            why: 'Hard eligibility ran deterministically first.',
            evidence: [
              {
                label: '#1 S0001 · score 0.912',
                quote: 'Built FastAPI microservice in Python backed by PostgreSQL',
                source: 'resume S0001.txt (projects, chars 120-178)',
                verified: true,
              },
            ],
            rule: 'The LLM never decides eligibility.',
            next_action: 'Inspect candidate evidence in the Dashboard.',
          },
          pending_action: null,
          data: { run_id: 'RUN-001' },
          tool_calls: [
            { tool: 'generate_shortlist', status: 'ok', latency_ms: 14.2, input_refs: {}, summary: '' },
          ],
          provider_used: 'deterministic',
          total_tokens: 0,
          estimated_cost_usd: 0,
          latency_ms: 15.0,
          safety_notes: [],
        });
      }
      if (String(body.message || '').toLowerCase().includes('shortlist')) {
        return ok({
          request_id: 'AST-CONFIRM-REQ',
          intent: 'generate_shortlist',
          text: 'I am ready to run the deterministic shortlist pipeline for REQ-01. Please confirm.',
          sections: null,
          pending_action: {
            tool: 'generate_shortlist',
            arguments: { requirement_id: 'REQ-01' },
            description: 'Run shortlist for REQ-01',
          },
          data: null,
          tool_calls: [{ tool: 'get_requirement', status: 'ok', latency_ms: 2.1, input_refs: {}, summary: '' }],
          provider_used: 'deterministic',
          total_tokens: 0,
          estimated_cost_usd: 0,
          latency_ms: 3.0,
          safety_notes: [],
        });
      }
      return ok({
        request_id: 'AST-OVERVIEW',
        intent: 'recruitment_overview',
        text: null,
        sections: {
          result: '300 candidates registered; 300 resumes processed; 86 need human review.',
          why: 'Counts are read directly from DuckDB tables.',
          evidence: [{ label: 'Total candidates', quote: '300', source: 'candidates table', verified: true }],
          rule: 'Low-confidence or flagged profiles go to the review queue.',
          next_action: 'Clear the human review queue.',
        },
        pending_action: null,
        data: null,
        tool_calls: [
          { tool: 'get_recruitment_overview', status: 'ok', latency_ms: 3.5, input_refs: {}, summary: '' },
        ],
        provider_used: 'deterministic',
        total_tokens: 0,
        estimated_cost_usd: 0,
        latency_ms: 4.1,
        safety_notes: [],
      });
    }

    return ok({});
  });

  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

function renderApp(initialPath = '/') {
  window.history.pushState({}, '', initialPath);
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <ToastProvider>
        <App />
      </ToastProvider>
    </QueryClientProvider>
  );
}

describe('AntBox Two-Page SaaS Application', () => {
  beforeEach(() => {
    window.localStorage.clear();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('enforces strict two-page navigation (Dashboard and AI Assistant only)', async () => {
    setupFetchMock('admin');
    renderApp('/');

    const nav = screen.getByRole('navigation', { name: 'Primary navigation' });
    const links = within(nav).getAllByRole('link');
    expect(links).toHaveLength(2);
    expect(links[0]).toHaveTextContent('Dashboard');
    expect(links[1]).toHaveTextContent('AI Assistant');

    expect(screen.getByText('ANTBOX')).toBeInTheDocument();
    expect(screen.getByText('AI-powered recruitment intelligence')).toBeInTheDocument();
  });

  it('renders all six Dashboard sections, expandable candidate evidence, and inline candidate drawer', async () => {
    setupFetchMock('admin');
    const user = userEvent.setup();
    renderApp('/');

    // Section A: 4 statistics & funnel
    expect(await screen.findByText('Total Candidates')).toBeInTheDocument();
    expect(screen.getByText('Profiles Processed')).toBeInTheDocument();
    expect(screen.getByText('Ready for Screening')).toBeInTheDocument();
    expect(screen.getByText('Requires Human Review')).toBeInTheDocument();
    expect(screen.getByText('1. Applications')).toBeInTheDocument();
    expect(screen.getByText('4. Shortlisted')).toBeInTheDocument();

    // Section B: Ranked shortlist & expandable "Why was this candidate selected?"
    const whyBtn = await screen.findByRole('button', { name: /Why was this candidate selected\?/i });
    await user.click(whyBtn);
    expect(
      await screen.findByText(/Built FastAPI microservice in Python backed by PostgreSQL/i)
    ).toBeInTheDocument();
    expect(screen.getByText(/Unmatched preferred: Docker/i)).toBeInTheDocument();

    // Section C: Open inline Candidate Detail Drawer for S0007
    const inspectBtn = await screen.findByRole('button', { name: /Inspect & review/i });
    await user.click(inspectBtn);
    expect(await screen.findByText(/Resume CGPA differs from registration CGPA\./i)).toBeInTheDocument();
    expect(screen.getByText('Registration Data')).toBeInTheDocument();
    expect(screen.getByText('Resume Extracted')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /Close candidate drawer/i }));

    // Section D: Inbox mandatory handoff vs safe draft
    expect(screen.getByText('M001')).toBeInTheDocument();
    expect(screen.getByText('Human handoff')).toBeInTheDocument();
    expect(screen.getByText('M002')).toBeInTheDocument();

    // Section E: Evaluation & release gates
    expect(screen.getByText('Evaluation & Release Health')).toBeInTheDocument();
    expect(screen.getByText(/60\/60/)).toBeInTheDocument();

    // Section F: Expandable System & Administration (admin sees routing controls)
    await user.click(screen.getByRole('button', { name: /System & Administration/i }));
    expect(await screen.findByText('Administrator Provider Routing')).toBeInTheDocument();
  });

  it('shows standalone system diagnostics and routing without a sign-in wall', async () => {
    setupFetchMock('recruiter');
    const user = userEvent.setup();
    renderApp('/');

    const sysToggle = await screen.findByRole('button', { name: /System & Administration/i });
    await user.click(sysToggle);
    expect(await screen.findByText('Administrator Provider Routing')).toBeInTheDocument();
  });

  it('navigates to AI Assistant, returns structured evidence response, and requires confirmation before shortlisting', async () => {
    setupFetchMock('recruiter');
    const user = userEvent.setup();
    renderApp('/');

    await user.click(screen.getByRole('link', { name: /AI Assistant/i }));
    expect(await screen.findByText(/Hello! I'm AntBox Assistant\./i)).toBeInTheDocument();

    // Click starter prompt -> structured Result / Why / Evidence / Rule / Next action
    await user.click(screen.getByRole('button', { name: /Explain the latest recruitment overview\./i }));
    expect(
      await screen.findByText(/300 candidates registered; 300 resumes processed; 86 need human review\./i)
    ).toBeInTheDocument();
    expect(screen.getByText(/1 tool call · deterministic/i)).toBeInTheDocument();

    // Consequential action requires explicit confirmation
    await user.click(screen.getByRole('button', { name: /Generate a shortlist for REQ-01\./i }));
    const confirmBtn = await screen.findByRole('button', { name: /Confirm & execute/i });
    await user.click(confirmBtn);
    expect(await screen.findByText(/Shortlist generated for REQ-01\./i)).toBeInTheDocument();

    await waitFor(() => {
      expect(screen.getByText(/Built FastAPI microservice in Python/i)).toBeInTheDocument();
    });
  });
});

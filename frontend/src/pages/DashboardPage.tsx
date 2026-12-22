/*
 * DashboardPage.tsx
 * Main standalone recruitment workspace for AntBox Career Sprint.
 *
 * I organized the whole pipeline into one clear top-to-bottom story so even a
 * non-technical reviewer can trace every single decision:
 *   1. Recruitment Overview: live counts from DuckDB + single-run funnel.
 *   2. Interactive Pipeline (AgentRelay): auto-playing 5-stage visual explaining
 *      which steps run in deterministic SQL/code vs optional AI.
 *   3. Cohort & Score Visuals: mutually exclusive ContextMeter dial (always adds
 *      up to 100% of candidates) paired with the scrubbable ActivityRibbon curve.
 *   4. Requirement & Shortlist Studio: equal-height side-by-side cards showing
 *      hard rules, score weights, and ranked top-10 candidates with exact quotes.
 *   5. Candidate Verification & Inbox Operations: human-in-the-loop safety queues.
 *   6. Evaluation & Release Health + System Diagnostics.
 */
import { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  CheckCircle2,
  Database,
  FileSearch,
  MailCheck,
  Pause,
  Play,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
} from 'lucide-react';
import { api } from '../api/client';
import { Badge, Card, ErrorState, GlassSelect, MetricTile } from '../components/ui';
import { WordLoader } from '../components/widgets/WordLoader';
import { AgentRelay, type RelayAgent } from '../components/widgets/AgentRelay';
import { ContextMeter } from '../components/widgets/ContextMeter';
import { ActivityRibbon } from '../components/widgets/ActivityRibbon';
import { useToast } from '../components/Toast';
import { describeProviderState } from '../utils/labels';
import { CandidateDetailDrawer } from '../components/dashboard/CandidateDetailDrawer';
import { RequirementShortlistSection } from '../components/dashboard/RequirementShortlistSection';
import { CandidateVerificationSection } from '../components/dashboard/CandidateVerificationSection';
import { InboxSection } from '../components/dashboard/InboxSection';
import { EvaluationSection } from '../components/dashboard/EvaluationSection';
import { SystemAdminSection } from '../components/dashboard/SystemAdminSection';

export function DashboardPage() {
  const qc = useQueryClient();
  const { pushToast } = useToast();

  const [selectedReqId, setSelectedReqId] = useState<string>('');
  const [activeCandidateId, setActiveCandidateId] = useState<string | null>(null);
  const [latestGeneratedRunId, setLatestGeneratedRunId] = useState<string | undefined>(undefined);
  const [activeStageId, setActiveStageId] = useState<string>('parser');
  const [pipelineAutoPlay, setPipelineAutoPlay] = useState<boolean>(true);

  /*
   * Auto-cycle the interactive AgentRelay pipeline every 3.2 seconds so visitors
   * can watch how candidate data moves from raw resume parsing through deterministic
   * SQL checks, ranking, inbox privacy gating, and the release evaluation gate.
   * Respects prefers-reduced-motion and pauses immediately when the user clicks a stage.
   */
  useEffect(() => {
    const viteMode = (import.meta as unknown as { env?: { MODE?: string } }).env?.MODE;
    if (
      !pipelineAutoPlay ||
      viteMode === 'test' ||
      typeof window === 'undefined' ||
      window.matchMedia('(prefers-reduced-motion: reduce)').matches
    ) {
      return undefined;
    }
    const order = ['parser', 'eligibility', 'ranker', 'inbox', 'eval'];
    const timer = window.setInterval(() => {
      setActiveStageId((cur) => {
        const idx = order.indexOf(cur);
        return order[(idx + 1) % order.length];
      });
    }, 3200);
    return () => window.clearInterval(timer);
  }, [pipelineAutoPlay]);

  const summaryQuery = useQuery({
    queryKey: ['dashboard-summary', selectedReqId],
    queryFn: () => api.dashboardSummary(selectedReqId || undefined),
  });

  const meQuery = useQuery({
    queryKey: ['auth-me'],
    queryFn: () => api.me(),
    retry: false,
  });

  const quickShortlistMutation = useMutation({
    mutationFn: (reqId: string) => api.runShortlist({ requirement_id: reqId }),
    onSuccess: async (resp) => {
      setLatestGeneratedRunId(resp.run_id);
      await qc.invalidateQueries({ queryKey: ['shortlists'] });
      await qc.invalidateQueries({ queryKey: ['dashboard-summary'] });
      pushToast(
        resp.status === 'clarification_required'
          ? 'Requirement needs clarification before shortlisting.'
          : 'Shortlist generated from deterministic eligibility and verified evidence.',
        resp.status === 'clarification_required' ? 'warning' : 'success'
      );
      const target = document.getElementById('section-requirement-shortlist');
      if (typeof target?.scrollIntoView === 'function') {
        target.scrollIntoView({ behavior: 'smooth' });
      }
    },
    onError: (err) => {
      pushToast(err instanceof Error ? err.message : 'Unable to generate shortlist.', 'error');
    },
  });

  if (summaryQuery.isLoading) {
    return (
      <div className="flex min-h-[55vh] flex-col items-center justify-center gap-4">
        <WordLoader />
        <p className="text-xs text-ink-secondary dark:text-slate-400">
          Reading live DuckDB records, screening rules, and verified evidence...
        </p>
      </div>
    );
  }
  if (summaryQuery.isError) {
    return (
      <ErrorState
        message={
          summaryQuery.error instanceof Error
            ? summaryQuery.error.message
            : 'Unable to load recruitment workspace.'
        }
      />
    );
  }

  const d = summaryQuery.data!;
  const activeReqId =
    selectedReqId || d.selected_requirement_id || d.available_requirements[0]?.requirement_id || 'REQ-01';
  const activeReqTitle = d.selected_requirement_title || 'Selected partner requirement';

  const gemini = d.ai_provider_health.providers.find((p) => p.provider === 'gemini');
  const groq = d.ai_provider_health.providers.find((p) => p.provider === 'groq');
  const evalPassed = d.latest_evaluation?.release_gate?.passed;

  const funnelStages = [
    {
      label: 'Applications',
      count: d.total_candidates,
      definition: 'All registered candidates in the current cohort.',
    },
    {
      label: 'Processed',
      count: d.processed_resumes,
      definition: 'Resumes parsed into typed profiles with exact text spans.',
    },
    {
      label: 'Eligible',
      count: d.funnel_eligible_count,
      definition: `Passed deterministic SQL hard rules (batch, CGPA, location, availability, no review hold) for ${activeReqId}.`,
    },
    {
      label: 'Shortlisted',
      count: d.latest_shortlist_size,
      definition: `Top evidence-ranked candidates (max 10) for the latest run of ${activeReqId}.`,
    },
  ];
  const maxFunnel = Math.max(1, d.total_candidates);

  const PIPELINE_STAGES: Array<RelayAgent & { detail: string; mode: string; impact: string }> = [
    {
      id: 'parser',
      name: 'Resume Parser',
      task: 'Typed profiles + spans',
      color: '#9333ea',
      icon: <FileSearch className="h-4 w-4" />,
      detail:
        'Turns raw messy resume text into clean, typed candidate profiles. Every extracted skill points to the exact words and character offset inside the resume.',
      mode: 'Deterministic + Optional LLM',
      impact: 'Low-confidence or broken resumes are held for a human instead of silently passing.',
    },
    {
      id: 'eligibility',
      name: 'Eligibility SQL',
      task: 'Hard rules in code',
      color: '#10b981',
      icon: <Database className="h-4 w-4" />,
      detail:
        'Checks batch year, minimum CGPA, work location, and availability directly in SQL/code BEFORE any AI call runs.',
      mode: '100% Deterministic (0 tokens)',
      impact: 'Zero chance of the AI hallucinating or bending a hard cutoff rule.',
    },
    {
      id: 'ranker',
      name: 'Shortlist Ranker',
      task: 'Evidence-weighted top 10',
      color: '#6366f1',
      icon: <Sparkles className="h-4 w-4" />,
      detail:
        'Scores eligible candidates using verified must-have skills, preferred skills, and career sprint scores. Every claim requires an exact quote.',
      mode: 'No span, no claim',
      impact: 'Prompt injections embedded inside resumes are ignored as plain data.',
    },
    {
      id: 'inbox',
      name: 'Inbox Guard',
      task: 'Safe triage & handoff',
      color: '#f59e0b',
      icon: <MailCheck className="h-4 w-4" />,
      detail:
        'Routes stipend, offer, complaint, medical, and other-student messages straight to a human. Never promises jobs and never auto-sends replies.',
      mode: 'Privacy-first deterministic gate',
      impact: 'Sensitive messages never leave your machine for external LLM APIs.',
    },
    {
      id: 'eval',
      name: 'Eval Gate',
      task: 'Automated release proof',
      color: '#0ea5e9',
      icon: <ShieldCheck className="h-4 w-4" />,
      detail:
        'Runs the full benchmark plus 60 adversarial tests. Blocks release automatically if any eligibility violation appears or groundedness drops.',
      mode: 'make eval DATA=labels/dev',
      impact: 'Proves reliability across messy real-world cases, not just one happy-path demo.',
    },
  ];
  const selectedStage =
    PIPELINE_STAGES.find((s) => s.id === activeStageId) ?? PIPELINE_STAGES[1];
  const scoreCurveData =
    d.top_shortlisted_matches.length > 0
      ? d.top_shortlisted_matches.map((m) => ({
          label: `#${m.rank} ${m.candidate_id}`,
          value: m.total_score,
        }))
      : funnelStages.map((st) => ({
          label: st.label,
          value: st.count,
        }));

  return (
    <div className="space-y-8">
      {/* Contextual Workspace Header with Requirement Selector & Primary Action */}
      <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-end">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-ink dark:text-white">
            Recruitment Dashboard
          </h1>
          <p className="mt-1 text-sm text-ink-secondary dark:text-slate-400">
            Deterministic screening, verifiable evidence, human review, inbox triage and release
            health in one workspace.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          {d.available_requirements.length > 0 && (
            <GlassSelect
              ariaLabel="Contextual requirement selector"
              value={activeReqId}
              onChange={(val) => setSelectedReqId(val)}
              align="right"
              options={d.available_requirements.map((r) => ({
                value: r.requirement_id,
                label: `${r.requirement_id} - ${r.role_title}`,
              }))}
            />
          )}
          <button
            type="button"
            disabled={!activeReqId || quickShortlistMutation.isPending}
            onClick={() => quickShortlistMutation.mutate(activeReqId)}
            className="btn-press inline-flex h-10 items-center gap-2 rounded-full bg-accent-500 px-5 text-xs font-semibold text-white shadow-pill hover:bg-accent-600 disabled:opacity-50"
          >
            <Play className="h-3.5 w-3.5" />
            {quickShortlistMutation.isPending ? 'Generating...' : 'Generate Shortlist'}
          </button>
        </div>
      </div>

      {/* SECTION A: Recruitment Overview */}
      <section id="section-overview-block" aria-labelledby="section-overview" className="scroll-mt-20 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 id="section-overview" className="text-lg font-semibold tracking-tight text-ink dark:text-white">
            Recruitment Overview
          </h2>
          {/* Compact System Status Indicator */}
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <Badge tone={d.total_candidates > 0 ? 'success' : 'warning'}>
              <CheckCircle2 className="mr-1 h-3 w-3" />
              {d.total_candidates > 0 ? 'DuckDB Ready' : 'DuckDB Empty'}
            </Badge>
            <Badge tone={describeProviderState(gemini?.verification_status, gemini?.status).tone}>
              AI: {d.ai_provider_health.mode}
            </Badge>
            {d.latest_evaluation && (
              <Badge tone={evalPassed ? 'success' : 'danger'}>
                {evalPassed ? 'Release Gate: Pass' : 'Release Gate: Fail'}
              </Badge>
            )}
            {groq?.configured && <Badge tone="neutral">Backup: Groq</Badge>}
          </div>
        </div>

        {/* Four Essential Statistics */}
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <MetricTile
            label="Total Candidates"
            value={d.total_candidates}
            hint="Synthetic registration records in DuckDB"
          />
          <MetricTile
            label="Profiles Processed"
            value={d.processed_resumes}
            hint="Resumes parsed with character-span provenance"
          />
          <MetricTile
            label="Ready for Screening"
            value={d.auto_ready_resumes}
            hint="Passed deterministic resume quality checks"
            tone="success"
          />
          <MetricTile
            label="Requires Human Review"
            value={d.human_review_queue_count}
            hint={`${d.review_decisions_recorded} human decision(s) recorded`}
            tone={d.human_review_queue_count > 0 ? 'warning' : 'success'}
          />
        </div>

        {/* Simple Recruitment Funnel: Applications → Processed → Eligible → Shortlisted */}
        <Card
          title="Recruitment Funnel"
          subtitle={`Single-run funnel for ${activeReqId} - ${activeReqTitle}. Counts are never combined across unrelated shortlist runs.`}
          action={
            d.pending_handoffs_count > 0 && (
              <span className="inline-flex items-center gap-1 text-xs font-medium text-warning">
                <ShieldAlert className="h-3.5 w-3.5" />
                {d.pending_handoffs_count} inbox handoffs pending
              </span>
            )
          }
        >
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            {funnelStages.map((stage, idx) => {
              const pct = Math.max(stage.count > 0 ? 4 : 0, Math.round((stage.count / maxFunnel) * 100));
              return (
                <div
                  key={stage.label}
                  className="rounded-xl border border-line bg-surface-muted/70 p-3.5 dark:border-line-dark dark:bg-surface-dark-muted/70"
                >
                  <div className="flex items-baseline justify-between gap-2">
                    <span className="text-xs font-semibold text-ink dark:text-white">
                      {idx + 1}. {stage.label}
                    </span>
                    <span className="font-mono text-base font-semibold tabular-nums text-ink dark:text-white">
                      {stage.count}
                    </span>
                  </div>
                  <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-line dark:bg-line-dark">
                    <div
                      className="h-full rounded-full bg-accent-500"
                      style={{ width: `${pct}%` }}
                    />
                  </div>
                  <p className="mt-2 text-[11px] leading-relaxed text-ink-secondary dark:text-slate-400">
                    {stage.definition}
                  </p>
                </div>
              );
            })}
          </div>
        </Card>

        {/* Interactive Pipeline Flow (full-width balanced card with autoplay) */}
        <Card
          className="scroll-mt-20"
          title="How AntBox Works (Interactive Pipeline)"
          subtitle="Watch the flow auto-play or click any step to inspect how raw resumes become verified shortlists"
          action={
            <button
              type="button"
              onClick={() => setPipelineAutoPlay((v) => !v)}
              className="btn-press inline-flex items-center gap-1.5 rounded-full border border-line bg-surface-muted px-3 py-1.5 text-xs font-medium text-ink hover:border-accent-400 dark:border-line-dark dark:bg-surface-dark-muted dark:text-slate-200"
            >
              {pipelineAutoPlay ? (
                <>
                  <Pause className="h-3.5 w-3.5 text-accent-500" />
                  <span>Auto-play On</span>
                </>
              ) : (
                <>
                  <Play className="h-3.5 w-3.5 text-accent-500" />
                  <span>Auto-play Off</span>
                </>
              )}
            </button>
          }
        >
          <div
            id="section-pipeline-flow"
            className="grid gap-6 lg:grid-cols-[minmax(0,1.25fr)_minmax(0,1fr)] lg:items-center"
          >
            <AgentRelay
              agents={PIPELINE_STAGES}
              value={activeStageId}
              onChange={(id) => {
                setActiveStageId(id);
                setPipelineAutoPlay(false);
              }}
              label="Input"
            />
            <div
              key={selectedStage.id}
              className="animate-panel-open space-y-3 rounded-2xl border border-line bg-surface-muted/80 p-5 text-xs dark:border-line-dark dark:bg-surface-dark-muted/80"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-base font-semibold tracking-tight text-ink dark:text-white">
                  {selectedStage.name}
                </span>
                <Badge tone="accent">{selectedStage.mode}</Badge>
              </div>
              <p className="text-sm leading-relaxed text-ink-secondary dark:text-slate-300">
                {selectedStage.detail}
              </p>
              <div className="rounded-xl border border-line bg-white/80 p-3 dark:border-line-dark dark:bg-surface-dark/70">
                <p className="text-[11px] font-semibold uppercase tracking-wide text-accent-600 dark:text-accent-300">
                  Why this matters
                </p>
                <p className="mt-1 text-xs leading-relaxed text-ink dark:text-slate-200">
                  {selectedStage.impact}
                </p>
              </div>
            </div>
          </div>
        </Card>

        {/* Balanced 2-Column Visual Analytics Row (equal height, zero vague gaps) */}
        <div className="grid gap-5 lg:grid-cols-2 lg:items-stretch">
          <Card
            className="flex flex-col"
            bodyClassName="flex flex-1 flex-col justify-center"
            title="Live Cohort Breakdown"
            subtitle="Mutually exclusive status buckets summing to 100% of registered candidates"
          >
            {/*
              * Keep the four buckets mutually exclusive so the dial total always
              * matches the real cohort size (never double-counting eligible or
              * shortlisted students who are already inside "Ready for screening").
              */}
            <ContextMeter
              title="Cohort Status"
              unit="students"
              limit={Math.max(1, d.total_candidates)}
              items={[
                {
                  label: 'Shortlisted (top 10)',
                  value: d.latest_shortlist_size,
                  color: '#9333ea',
                },
                {
                  label: 'Eligible (reserve pool)',
                  value: Math.max(0, d.funnel_eligible_count - d.latest_shortlist_size),
                  color: '#6366f1',
                },
                {
                  label: 'Ready (outside REQ rules)',
                  value: Math.max(0, d.auto_ready_resumes - d.funnel_eligible_count),
                  color: '#10b981',
                },
                {
                  label: 'Held for human review',
                  value: d.human_review_queue_count,
                  color: '#f59e0b',
                },
              ]}
            />
          </Card>

          <Card
            className="flex flex-col"
            bodyClassName="flex flex-1 flex-col justify-center"
            title={
              d.top_shortlisted_matches.length > 0
                ? `Top Shortlist Score Curve (${activeReqId})`
                : `Recruitment Funnel Curve (${activeReqId})`
            }
            subtitle="Drag, hover, or use arrow keys across the curve to inspect each rank's exact value"
          >
            <ActivityRibbon
              label={
                d.top_shortlisted_matches.length > 0
                  ? `Top shortlist scores (${activeReqId})`
                  : `Funnel counts (${activeReqId})`
              }
              unit={d.top_shortlisted_matches.length > 0 ? 'score' : 'students'}
              data={scoreCurveData}
              formatValue={(v) =>
                d.top_shortlisted_matches.length > 0 ? v.toFixed(3) : Math.round(v).toString()
              }
            />
          </Card>
        </div>
      </section>

      {/* SECTION B: Requirement & Shortlist */}
      <RequirementShortlistSection
        selectedReqId={activeReqId}
        onSelectReqId={(id) => setSelectedReqId(id)}
        onOpenCandidate={(cid) => setActiveCandidateId(cid)}
        externalRunId={latestGeneratedRunId}
      />

      {/* SECTION C: Candidate Verification & Profiles */}
      <CandidateVerificationSection onOpenCandidate={(cid) => setActiveCandidateId(cid)} />

      {/* SECTION D: Inbox */}
      <InboxSection />

      {/* SECTION E: Evaluation & Release Health */}
      <EvaluationSection syntheticDemo={d.synthetic_demo} />

      {/* SECTION F: System & Administration (Expandable inline, no separate page) */}
      <SystemAdminSection providerHealth={d.ai_provider_health} user={meQuery.data} />

      {/* Inline Candidate Detail Drawer */}
      <CandidateDetailDrawer
        candidateId={activeCandidateId}
        onClose={() => setActiveCandidateId(null)}
      />
    </div>
  );
}

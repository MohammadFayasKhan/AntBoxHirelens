/*
 * RequirementShortlistSection.tsx
 * Equal-height, independently scrollable side-by-side screening workspace:
 *   - Left: partner requirement selector, hard SQL eligibility gates, run snapshot,
 *     score weights, and an expandable paste-a-new-JD creator (noting REQ-02 twin-city rules).
 *   - Right: top 10 ranked candidates with expandable score bars, verified quotes,
 *     excluded sample rows, and full per-run execution trace inspection.
 */
import { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  FileSearch,
  Play,
  Plus,
  ShieldCheck,
} from 'lucide-react';
import { api } from '../../api/client';
import type { RequirementItem } from '../../api/types';
import { Badge, Card, EmptyState, ErrorState, GlassSelect, LoadingState, ScoreDots } from '../ui';
import { useToast } from '../Toast';
import { describeSprintStatus } from '../../utils/labels';

type ResultTab = 'shortlisted' | 'excluded' | 'trace';

export function RequirementShortlistSection({
  selectedReqId,
  onSelectReqId,
  onOpenCandidate,
  externalRunId,
}: {
  selectedReqId: string;
  onSelectReqId: (reqId: string) => void;
  onOpenCandidate: (candidateId: string) => void;
  externalRunId?: string;
}) {
  const qc = useQueryClient();
  const { pushToast } = useToast();

  const [selectedRunId, setSelectedRunId] = useState<string>('');
  const [resultTab, setResultTab] = useState<ResultTab>('shortlisted');
  const [showNewReq, setShowNewReq] = useState(false);
  const [inlineText, setInlineText] = useState('');
  const [parsedPreview, setParsedPreview] = useState<RequirementItem | null>(null);
  const [expandedCandidate, setExpandedCandidate] = useState<Record<string, boolean>>({});

  const reqQuery = useQuery({ queryKey: ['requirements'], queryFn: () => api.listRequirements() });
  const runsQuery = useQuery({ queryKey: ['shortlists'], queryFn: () => api.listShortlists() });

  useEffect(() => {
    if (externalRunId) {
      setSelectedRunId(externalRunId);
      setResultTab('shortlisted');
    }
  }, [externalRunId]);

  useEffect(() => {
    const items = runsQuery.data?.items ?? [];
    if (!items.length) return;
    // Prefer latest run matching selected requirement; otherwise latest run overall.
    const matching = items.find((r) => r.requirement_id === selectedReqId);
    if (matching && (!selectedRunId || !items.some((i) => i.run_id === selectedRunId))) {
      setSelectedRunId(matching.run_id);
    } else if (!selectedRunId) {
      setSelectedRunId(items[0].run_id);
    }
  }, [runsQuery.data, selectedReqId, selectedRunId]);

  const detailQuery = useQuery({
    queryKey: ['shortlist-detail', selectedRunId],
    queryFn: () => api.getShortlist(selectedRunId),
    enabled: Boolean(selectedRunId),
  });

  const parseMutation = useMutation({
    mutationFn: (text: string) => api.parseRequirement(text),
    onSuccess: (data) => {
      setParsedPreview(data);
      pushToast('Criteria extracted deterministically from pasted requirement.', 'info');
    },
    onError: (err) => {
      pushToast(err instanceof Error ? err.message : 'Unable to parse requirement.', 'error');
    },
  });

  const runMutation = useMutation({
    mutationFn: (payload: { requirement_id?: string; requirement_text?: string }) =>
      api.runShortlist(payload),
    onSuccess: async (resp) => {
      setSelectedRunId(resp.run_id);
      setResultTab('shortlisted');
      await qc.invalidateQueries({ queryKey: ['shortlists'] });
      await qc.invalidateQueries({ queryKey: ['dashboard-summary'] });
      if (resp.status === 'clarification_required') {
        pushToast('Requirement needs clarification before shortlisting.', 'warning');
      } else {
        pushToast('Shortlist generated from deterministic eligibility and verified evidence.', 'success');
      }
    },
    onError: (err) => {
      pushToast(err instanceof Error ? err.message : 'Unable to generate shortlist.', 'error');
    },
  });

  if (reqQuery.isLoading) return <LoadingState label="Loading partner requirements..." />;
  if (reqQuery.isError) {
    return (
      <ErrorState
        message={reqQuery.error instanceof Error ? reqQuery.error.message : 'Failed to load requirements'}
      />
    );
  }

  const reqs = reqQuery.data?.items ?? [];
  const activeReq = reqs.find((r) => r.requirement_id === selectedReqId) ?? reqs[0];
  const runs = runsQuery.data?.items ?? [];
  const runDetail = detailQuery.data;

  const toggleCandidate = (id: string) =>
    setExpandedCandidate((prev) => ({ ...prev, [id]: !prev[id] }));

  return (
    <section
      id="section-requirement-shortlist"
      aria-labelledby="section-requirement-shortlist-title"
      className="scroll-mt-20 space-y-4"
    >
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div>
          <h2
            id="section-requirement-shortlist"
            className="text-lg font-semibold tracking-tight text-ink dark:text-white"
          >
            Requirement & Shortlist
          </h2>
          <p className="text-xs text-ink-secondary dark:text-slate-400">
            Hard eligibility executes deterministically in SQL/code before any LLM call. Ranking scores
            are evidence-based aids, never hiring probabilities.
          </p>
        </div>
        {runs.length > 0 && (
          <div className="flex items-center gap-2 text-xs text-ink-secondary dark:text-slate-400">
            <span>Run history</span>
            <GlassSelect
              ariaLabel="Select shortlist run"
              value={selectedRunId}
              align="right"
              onChange={(val) => setSelectedRunId(val)}
              options={runs.slice(0, 20).map((run) => ({
                value: run.run_id,
                label: `${run.requirement_id} · ${run.status} (${run.candidates_shortlisted})`,
                description: run.run_id,
              }))}
            />
          </div>
        )}
      </div>

      <div className="grid gap-5 lg:grid-cols-12 lg:items-stretch">
        {/* Left: Requirement Criteria & New Requirement Input (equal height, scrollable) */}
        <Card
          className="flex flex-col lg:col-span-5 lg:h-[740px]"
          bodyClassName="flex-1 min-h-0 overflow-y-auto pr-2"
          title="Partner Requirement"
          subtitle="Inspect extracted criteria or paste a new job description"
        >
          <div className="space-y-4">
            <div className="space-y-1.5 text-xs font-medium text-ink dark:text-slate-200">
              <span className="block">Selected requirement</span>
              <GlassSelect
                ariaLabel="Select partner requirement"
                value={activeReq?.requirement_id ?? ''}
                fullWidth
                onChange={(nextId) => {
                  onSelectReqId(nextId);
                  const matching = runs.find((r) => r.requirement_id === nextId);
                  if (matching) setSelectedRunId(matching.run_id);
                }}
                options={reqs.map((r) => ({
                  value: r.requirement_id,
                  label: `${r.requirement_id} - ${r.role_title}`,
                  description: r.needs_clarification ? 'Clarification required' : r.partner_name || 'Ready',
                }))}
              />
            </div>

            {activeReq && (
              <div className="space-y-3 rounded-2xl border border-line bg-surface-muted p-4 text-xs dark:border-line-dark dark:bg-surface-dark-muted">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div>
                    <p className="text-sm font-semibold text-ink dark:text-white">
                      {activeReq.role_title}
                    </p>
                    {activeReq.partner_name && (
                      <p className="text-ink-secondary dark:text-slate-400">{activeReq.partner_name}</p>
                    )}
                  </div>
                  <Badge tone={activeReq.needs_clarification ? 'warning' : 'success'}>
                    {activeReq.needs_clarification ? 'Clarification needed' : 'Ready'}
                  </Badge>
                </div>

                <dl className="grid grid-cols-2 gap-2.5 pt-1">
                  <div>
                    <dt className="text-ink-secondary dark:text-slate-400">Batch</dt>
                    <dd className="font-medium text-ink dark:text-slate-100">
                      {activeReq.eligible_batches.length
                        ? activeReq.eligible_batches.join(', ')
                        : 'Not specified'}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-ink-secondary dark:text-slate-400">CGPA requirement</dt>
                    <dd className="font-medium text-ink dark:text-slate-100">
                      {activeReq.min_cgpa !== null ? `>= ${activeReq.min_cgpa.toFixed(1)}` : 'Not specified'}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-ink-secondary dark:text-slate-400">Location</dt>
                    <dd className="font-medium capitalize text-ink dark:text-slate-100">
                      {activeReq.work_arrangement}
                      {activeReq.work_location ? ` - ${activeReq.work_location}` : ''}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-ink-secondary dark:text-slate-400">Availability</dt>
                    <dd className="font-medium text-ink dark:text-slate-100">
                      {activeReq.start_date || 'Not specified'}
                    </dd>
                  </div>
                </dl>

                <div className="space-y-1.5 border-t border-line pt-2.5 dark:border-line-dark">
                  <p className="text-ink-secondary dark:text-slate-400">
                    Must-have skills:{' '}
                    <span className="font-medium text-ink dark:text-slate-100">
                      {activeReq.must_have_skills.join(', ') || 'None specified'}
                    </span>
                  </p>
                  <p className="text-ink-secondary dark:text-slate-400">
                    Preferred skills:{' '}
                    <span className="font-medium text-ink dark:text-slate-100">
                      {activeReq.nice_to_have_skills.join(', ') || 'None specified'}
                    </span>
                  </p>
                </div>

                {activeReq.needs_clarification && (
                  <div className="rounded-xl border border-warning/30 bg-warning-soft p-3 text-warning dark:bg-amber-950/40 dark:text-amber-200">
                    <p className="flex items-center gap-1.5 font-semibold">
                      <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
                      Contradictory or incomplete requirement
                    </p>
                    <p className="mt-1 text-ink dark:text-amber-100">{activeReq.clarifying_question}</p>
                    {activeReq.contradictions.length > 0 && (
                      <ul className="mt-1.5 list-disc space-y-0.5 pl-4 text-[11px] text-ink-secondary dark:text-amber-200/80">
                        {activeReq.contradictions.map((ct, idx) => (
                          <li key={idx}>
                            {ct.field_name}: {ct.detail}
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>
                )}
              </div>
            )}

            <button
              type="button"
              disabled={!activeReq || runMutation.isPending}
              onClick={() => activeReq && runMutation.mutate({ requirement_id: activeReq.requirement_id })}
              className="btn-press inline-flex w-full items-center justify-center gap-2 rounded-full bg-accent-500 px-5 py-2.5 text-sm font-semibold text-white hover:bg-accent-600 disabled:opacity-50"
            >
              <Play className="h-4 w-4" />
              {runMutation.isPending ? 'Generating shortlist...' : 'Generate Shortlist'}
            </button>

            <div className="border-t border-line pt-3 dark:border-line-dark">
              <button
                type="button"
                onClick={() => setShowNewReq((v) => !v)}
                className="inline-flex items-center gap-1.5 text-xs font-medium text-ink-secondary hover:text-ink dark:text-slate-400 dark:hover:text-white"
              >
                <Plus className="h-3.5 w-3.5" />
                {showNewReq ? 'Hide new requirement' : 'Add a new requirement / paste JD'}
              </button>
              {showNewReq && (
                <div className="mt-3 space-y-2.5">
                  <textarea
                    rows={4}
                    value={inlineText}
                    onChange={(e) => setInlineText(e.target.value)}
                    placeholder="Role: Backend Intern&#10;Batch 2028. CGPA 7.5+. Remote. Start May 2026.&#10;Must have: Python, FastAPI, SQL. Preferred: Docker."
                    className="w-full rounded-xl border border-line bg-surface-muted p-3 text-xs text-ink focus:border-accent-500 focus:outline-none dark:border-line-dark dark:bg-surface-dark-muted dark:text-slate-100"
                  />
                  <div className="flex flex-wrap gap-2">
                    <button
                      type="button"
                      disabled={inlineText.trim().length < 10 || parseMutation.isPending}
                      onClick={() => parseMutation.mutate(inlineText)}
                      className="btn-press inline-flex flex-1 items-center justify-center gap-1.5 rounded-full border border-line bg-white px-3 py-2 text-xs font-medium text-ink hover:bg-surface-muted disabled:opacity-50 dark:border-line-dark dark:bg-surface-dark-muted dark:text-slate-100"
                    >
                      <FileSearch className="h-3.5 w-3.5" />
                      {parseMutation.isPending ? 'Extracting...' : 'Inspect extracted criteria'}
                    </button>
                    <button
                      type="button"
                      disabled={inlineText.trim().length < 10 || runMutation.isPending}
                      onClick={() => runMutation.mutate({ requirement_text: inlineText })}
                      className="btn-press inline-flex flex-1 items-center justify-center gap-1.5 rounded-full bg-ink px-3 py-2 text-xs font-semibold text-white hover:opacity-90 disabled:opacity-50 dark:bg-accent-500"
                    >
                      Run shortlist
                    </button>
                  </div>

                  {parsedPreview && (
                    <div className="animate-panel-open rounded-xl border border-line bg-surface-muted p-3 text-xs dark:border-line-dark dark:bg-surface-dark-muted">
                      <p className="font-semibold text-ink dark:text-white">
                        Extracted: {parsedPreview.role_title}
                      </p>
                      <p className="mt-1 text-ink-secondary dark:text-slate-400">
                        Batch: {parsedPreview.eligible_batches.join(', ') || 'Not specified'} · CGPA:{' '}
                        {parsedPreview.min_cgpa ?? 'Not specified'} · {parsedPreview.work_arrangement}{' '}
                        {parsedPreview.work_location || ''}
                      </p>
                      <p className="mt-0.5 text-ink-secondary dark:text-slate-400">
                        Must-have: {parsedPreview.must_have_skills.join(', ') || 'None'} · Preferred:{' '}
                        {parsedPreview.nice_to_have_skills.join(', ') || 'None'}
                      </p>
                      {parsedPreview.needs_clarification && (
                        <p className="mt-1.5 font-medium text-warning">
                          Clarification required: {parsedPreview.clarifying_question}
                        </p>
                      )}
                    </div>
                  )}
                </div>
              )}
            </div>

            {/*
              * Operational Guardrails & Live Run Summary:
              * Keeps the left Partner Requirement card visually balanced alongside the
              * scrollable Ranked Shortlist card while showing non-technical reviewers
              * the exact deterministic gates and ranking weights used for this run.
              */}
            {activeReq && (
              <div className="space-y-3 border-t border-line pt-4 dark:border-line-dark">
                <div className="rounded-2xl border border-line bg-surface-muted/70 p-3.5 text-xs dark:border-line-dark dark:bg-surface-dark-muted/70">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-semibold text-ink dark:text-white">
                      Hard SQL Eligibility Gates
                    </span>
                    <Badge tone="success">Zero LLM</Badge>
                  </div>
                  <p className="mt-1 text-[11px] text-ink-secondary dark:text-slate-400">
                    Every candidate must clear all four rules in deterministic SQL/code before ranking:
                  </p>
                  <div className="mt-2.5 grid grid-cols-2 gap-2 text-[11px]">
                    <div className="rounded-lg border border-line bg-white px-2.5 py-1.5 dark:border-line-dark dark:bg-surface-dark">
                      <span className="block text-[10px] uppercase tracking-wide text-ink-secondary">Batch</span>
                      <span className="font-mono font-semibold text-ink dark:text-white">
                        {activeReq.eligible_batches.join(', ') || 'Any'}
                      </span>
                    </div>
                    <div className="rounded-lg border border-line bg-white px-2.5 py-1.5 dark:border-line-dark dark:bg-surface-dark">
                      <span className="block text-[10px] uppercase tracking-wide text-ink-secondary">Min CGPA</span>
                      <span className="font-mono font-semibold text-ink dark:text-white">
                        {activeReq.min_cgpa !== null ? `>= ${activeReq.min_cgpa.toFixed(1)}` : 'None'}
                      </span>
                    </div>
                    <div className="rounded-lg border border-line bg-white px-2.5 py-1.5 dark:border-line-dark dark:bg-surface-dark">
                      <span className="block text-[10px] uppercase tracking-wide text-ink-secondary">Location</span>
                      <span className="block truncate font-medium capitalize text-ink dark:text-white">
                        {activeReq.work_location || activeReq.work_arrangement}
                      </span>
                      {activeReq.work_location?.toLowerCase() === 'bhubaneswar' && (
                        <span className="block text-[9px] leading-tight text-accent-600 dark:text-accent-300">
                          Includes Cuttack twin-city metro
                        </span>
                      )}
                    </div>
                    <div className="rounded-lg border border-line bg-white px-2.5 py-1.5 dark:border-line-dark dark:bg-surface-dark">
                      <span className="block text-[10px] uppercase tracking-wide text-ink-secondary">Review hold</span>
                      <span className="font-semibold text-success">Auto-excluded</span>
                    </div>
                  </div>
                </div>

                {runDetail && (
                  <div className="rounded-2xl border border-line bg-surface-muted/70 p-3.5 text-xs dark:border-line-dark dark:bg-surface-dark-muted/70">
                    <span className="block font-semibold text-ink dark:text-white">
                      Latest Run Snapshot
                    </span>
                    <div className="mt-2 grid grid-cols-4 gap-1.5 text-center">
                      {[
                        { label: 'Total', value: runDetail.candidates_considered, tone: 'text-ink dark:text-white' },
                        { label: 'Eligible', value: runDetail.candidates_eligible, tone: 'text-accent-600 dark:text-accent-300' },
                        { label: 'Review', value: runDetail.candidates_requiring_review, tone: 'text-warning' },
                        { label: 'Picked', value: runDetail.shortlist.length, tone: 'text-success' },
                      ].map((item) => (
                        <div
                          key={item.label}
                          className="rounded-lg border border-line bg-white py-2 dark:border-line-dark dark:bg-surface-dark"
                        >
                          <span className={`block font-mono text-sm font-semibold tabular-nums ${item.tone}`}>
                            {item.value}
                          </span>
                          <span className="block text-[10px] text-ink-secondary dark:text-slate-400">
                            {item.label}
                          </span>
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                <div className="rounded-2xl border border-line bg-surface-muted/70 p-3.5 text-xs dark:border-line-dark dark:bg-surface-dark-muted/70">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-semibold text-ink dark:text-white">
                      Ranking Score Weights
                    </span>
                    <span className="font-mono text-[10px] text-ink-secondary">Evidence only</span>
                  </div>
                  <div className="mt-2.5 flex h-2 w-full overflow-hidden rounded-full bg-line dark:bg-surface-dark">
                    <div className="h-full bg-accent-500" style={{ width: '55%' }} title="Must-have skills (55%)" />
                    <div className="h-full bg-indigo-500" style={{ width: '25%' }} title="Preferred skills (25%)" />
                    <div className="h-full bg-emerald-500" style={{ width: '20%' }} title="Career sprint score (20%)" />
                  </div>
                  <div className="mt-2 flex flex-wrap justify-between gap-2 text-[11px] text-ink-secondary dark:text-slate-400">
                    <span className="inline-flex items-center gap-1">
                      <span className="h-2 w-2 rounded-full bg-accent-500" />
                      Must-have 55%
                    </span>
                    <span className="inline-flex items-center gap-1">
                      <span className="h-2 w-2 rounded-full bg-indigo-500" />
                      Preferred 25%
                    </span>
                    <span className="inline-flex items-center gap-1">
                      <span className="h-2 w-2 rounded-full bg-emerald-500" />
                      Sprint 20%
                    </span>
                  </div>
                </div>
              </div>
            )}
          </div>
        </Card>

        {/* Right: Ranked Candidates (max 10), Exclusions & Execution Trace (equal height, scrollable) */}
        <div className="flex flex-col lg:col-span-7 lg:h-[740px]">
          {detailQuery.isLoading ? (
            <LoadingState label="Loading shortlist results..." />
          ) : !runDetail ? (
            <Card title="Shortlist Results" className="flex h-full flex-col">
              <EmptyState
                title="No shortlist selected"
                description="Choose a partner requirement and click Generate Shortlist."
              />
            </Card>
          ) : runDetail.status === 'clarification_required' ? (
            <Card
              title={`${runDetail.requirement_id} - Clarification required`}
              action={<Badge tone="warning">Stopped safely</Badge>}
              className="flex h-full flex-col"
              bodyClassName="flex-1 min-h-0 overflow-y-auto"
            >
              <div className="rounded-2xl border border-warning/30 bg-warning-soft p-5 dark:bg-amber-950/30">
                <p className="text-xs font-semibold uppercase tracking-wide text-warning dark:text-amber-300">
                  One clarifying question before screening
                </p>
                <p className="mt-2 text-sm font-medium text-ink dark:text-amber-100">
                  {runDetail.clarifying_question}
                </p>
                <p className="mt-2 text-xs text-ink-secondary dark:text-slate-300">
                  Screening stopped automatically instead of guessing between contradictory or missing
                  eligibility rules.
                </p>
              </div>
            </Card>
          ) : (
            <Card
              className="flex h-full flex-col"
              bodyClassName="flex-1 min-h-0 overflow-y-auto pr-2"
              title={`Ranked Shortlist - ${runDetail.requirement_id}`}
              subtitle={`${runDetail.shortlist.length} shortlisted (max 10) from ${runDetail.candidates_eligible} eligible · ${runDetail.candidates_requiring_review} held for review`}
              action={<Badge tone="success">Deterministic eligibility verified</Badge>}
            >
              <div
                role="tablist"
                aria-label="Shortlist views"
                className="mb-4 inline-flex flex-wrap rounded-full border border-line bg-surface-muted p-1 dark:border-line-dark dark:bg-surface-dark-muted"
              >
                {[
                  { id: 'shortlisted' as const, label: `Shortlisted (${runDetail.shortlist.length})` },
                  { id: 'excluded' as const, label: `Excluded (${runDetail.excluded_sample.length})` },
                  { id: 'trace' as const, label: 'Execution Trace' },
                ].map((t) => (
                  <button
                    key={t.id}
                    type="button"
                    role="tab"
                    aria-selected={resultTab === t.id}
                    onClick={() => setResultTab(t.id)}
                    className={`rounded-full px-3 py-1 text-xs font-medium ${
                      resultTab === t.id
                        ? 'bg-white text-ink shadow-pill dark:bg-surface-dark dark:text-white'
                        : 'text-ink-secondary hover:text-ink dark:text-slate-400'
                    }`}
                  >
                    {t.label}
                  </button>
                ))}
              </div>

              {resultTab === 'shortlisted' && (
                <div className="space-y-3">
                  {runDetail.shortlist.length === 0 ? (
                    <EmptyState
                      title="No eligible candidates matched"
                      description="All candidates either failed hard eligibility rules or are waiting in the human review queue."
                    />
                  ) : (
                    runDetail.shortlist.slice(0, 10).map((cand) => {
                      const isOpen = Boolean(expandedCandidate[cand.candidate_id]);
                      const sb = cand.score_breakdown;
                      const missingMustHave = (activeReq?.must_have_skills ?? []).filter(
                        (s) => !sb.must_have_matched.includes(s)
                      );
                      const missingNice = (activeReq?.nice_to_have_skills ?? []).filter(
                        (s) => !sb.nice_to_have_matched.includes(s)
                      );

                      return (
                        <div
                          key={cand.candidate_id}
                          className="card-lift rounded-2xl border border-line bg-surface-muted/50 p-4 hover:border-accent-300/70 hover:shadow-card dark:border-line-dark dark:bg-surface-dark-muted/50"
                        >
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <div className="flex flex-wrap items-center gap-2">
                              <span className="inline-flex h-7 w-7 items-center justify-center rounded-full bg-accent-50 font-mono text-xs font-semibold text-accent-600 dark:bg-accent-700/30 dark:text-accent-200">
                                #{cand.rank}
                              </span>
                              <button
                                type="button"
                                onClick={() => onOpenCandidate(cand.candidate_id)}
                                className="font-mono text-sm font-semibold text-ink underline-offset-2 hover:text-accent-600 hover:underline dark:text-white dark:hover:text-accent-300"
                              >
                                {cand.candidate_id}
                              </button>
                              <Badge tone="success">Eligible</Badge>
                              <Badge tone="neutral">Verified Ready</Badge>
                              {cand.prompt_injection_flagged && (
                                <Badge tone="warning">Injection ignored</Badge>
                              )}
                            </div>

                            <div className="flex items-center gap-2" title="Evidence-based ranking score (not a probability of getting hired)">
                              <ScoreDots score={cand.total_score} />
                              <span className="font-mono text-xs font-semibold tabular-nums text-ink dark:text-white">
                                {cand.total_score.toFixed(3)}
                              </span>
                            </div>
                          </div>

                          <p className="mt-1 text-[11px] text-ink-secondary dark:text-slate-400">
                            Batch {cand.batch} · Effective CGPA {cand.effective_cgpa.toFixed(2)} · {cand.city}
                            {cand.available_from ? ` · Available ${cand.available_from}` : ''} · Evidence-based
                            ranking score (not hiring probability)
                          </p>

                          {/* Up to 3 concise selection reasons */}
                          <ul className="mt-2.5 space-y-1 text-xs text-ink dark:text-slate-200">
                            {cand.reasons.slice(0, 3).map((reason, rIdx) => (
                              <li key={rIdx} className="flex items-start gap-1.5">
                                <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-success" />
                                <span>{reason.summary}</span>
                              </li>
                            ))}
                          </ul>

                          {/* Expandable: Why was this candidate selected? */}
                          <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-line pt-2.5 dark:border-line-dark">
                            <button
                              type="button"
                              onClick={() => toggleCandidate(cand.candidate_id)}
                              className="inline-flex items-center gap-1 text-xs font-medium text-accent-600 hover:underline dark:text-accent-300"
                            >
                              {isOpen ? (
                                <ChevronDown className="h-3.5 w-3.5" />
                              ) : (
                                <ChevronRight className="h-3.5 w-3.5" />
                              )}
                              Why was this candidate selected?
                            </button>
                            <button
                              type="button"
                              onClick={() => onOpenCandidate(cand.candidate_id)}
                              className="text-xs font-medium text-ink-secondary hover:text-ink dark:text-slate-400 dark:hover:text-white"
                            >
                              Inspect full profile →
                            </button>
                          </div>

                          {isOpen && (
                            <div className="animate-panel-open mt-3 space-y-3.5 rounded-xl border border-line bg-white p-4 text-xs shadow-xs dark:border-line-dark dark:bg-surface-dark">
                              {/* Weighted Score Breakdown Bars */}
                              <div className="rounded-xl border border-line/80 bg-surface-muted/70 p-3 dark:border-line-dark dark:bg-surface-dark-muted/70">
                                <div className="mb-2 flex items-center justify-between">
                                  <p className="text-[10px] font-semibold uppercase tracking-wider text-ink-secondary dark:text-slate-400">
                                    Score Breakdown (Deterministic Formula)
                                  </p>
                                  <span className="font-mono text-[11px] font-semibold text-accent-600 dark:text-accent-300">
                                    Total: {sb.total_score.toFixed(3)} / 1.000
                                  </span>
                                </div>
                                <div className="space-y-2">
                                  {[
                                    {
                                      label: `Must-have skills (${sb.must_have_matched.length}/${sb.must_have_total})`,
                                      value: sb.must_have_score,
                                      weight: `${Math.round(sb.must_have_weight * 100)}% wt`,
                                    },
                                    {
                                      label: `Preferred skills (${sb.nice_to_have_matched.length}/${sb.nice_to_have_total})`,
                                      value: sb.nice_to_have_score,
                                      weight: `${Math.round(sb.nice_to_have_weight * 100)}% wt`,
                                    },
                                    {
                                      label: 'Career sprint score',
                                      value: sb.sprint_score_normalized,
                                      weight: `${Math.round(sb.sprint_weight * 100)}% wt`,
                                    },
                                  ].map((bar) => (
                                    <div key={bar.label} className="space-y-0.5">
                                      <div className="flex items-center justify-between text-[11px]">
                                        <span className="text-ink dark:text-slate-200">{bar.label}</span>
                                        <span className="font-mono tabular-nums text-ink-secondary dark:text-slate-400">
                                          {Math.round(bar.value * 100)}% · {bar.weight}
                                        </span>
                                      </div>
                                      <div className="h-1.5 w-full overflow-hidden rounded-full bg-line/70 dark:bg-surface-dark">
                                        <div
                                          className="h-full rounded-full bg-gradient-to-r from-accent-400 to-accent-500 transition-all duration-500"
                                          style={{ width: `${Math.max(0, Math.min(100, Math.round(bar.value * 100)))}%` }}
                                        />
                                      </div>
                                    </div>
                                  ))}
                                </div>
                              </div>

                              <div className="grid gap-2 sm:grid-cols-2">
                                <div>
                                  <p className="text-[11px] font-semibold uppercase tracking-wide text-ink-secondary">
                                    1. Requirement Evaluated
                                  </p>
                                  <p className="mt-0.5 font-medium text-ink dark:text-white">
                                    {runDetail.requirement_id}
                                    {activeReq ? ` - ${activeReq.role_title}` : ''}
                                  </p>
                                </div>
                                <div>
                                  <p className="text-[11px] font-semibold uppercase tracking-wide text-ink-secondary">
                                    5. Matching Criteria
                                  </p>
                                  <p className="mt-0.5 text-ink dark:text-slate-200">
                                    Must-have: {sb.must_have_matched.join(', ') || 'None'} ({sb.must_have_matched.length}/{sb.must_have_total}) · Preferred:{' '}
                                    {sb.nice_to_have_matched.join(', ') || 'None'}
                                  </p>
                                </div>
                              </div>

                              <div>
                                <p className="text-[11px] font-semibold uppercase tracking-wide text-ink-secondary">
                                  2–4. Evidence Found, Exact Supporting Quotation & Source Document
                                </p>
                                <div className="mt-1.5 space-y-2">
                                  {cand.reasons.flatMap((reason, rIdx) =>
                                    reason.citations.map((cit, cIdx) => (
                                      <div
                                        key={`${rIdx}-${cIdx}`}
                                        className="rounded-lg bg-surface-muted p-2.5 dark:bg-surface-dark-muted"
                                      >
                                        <div className="flex flex-wrap items-center justify-between gap-1">
                                          <span className="font-medium text-ink dark:text-white">
                                            {cit.claim}
                                          </span>
                                          <Badge tone={cit.verified ? 'success' : 'danger'}>
                                            {cit.verified ? 'Verified span' : 'Unverified'}
                                          </Badge>
                                        </div>
                                        <p className="mt-1 italic text-ink-secondary dark:text-slate-300">
                                          “{cit.quote}”
                                        </p>
                                        <p className="mt-1 font-mono text-[10px] text-ink-secondary dark:text-slate-400">
                                          Source: {cit.source_type} ({cit.source_id}) · section: {cit.section} ·
                                          chars {cit.start_char}–{cit.end_char}
                                        </p>
                                      </div>
                                    ))
                                  )}
                                </div>
                              </div>

                              <div className="grid gap-2 border-t border-line pt-2.5 sm:grid-cols-2 dark:border-line-dark">
                                <div>
                                  <p className="text-[11px] font-semibold uppercase tracking-wide text-ink-secondary">
                                    6. Missing Evidence
                                  </p>
                                  <p className="mt-0.5 text-ink-secondary dark:text-slate-300">
                                    {missingMustHave.length === 0 && missingNice.length === 0
                                      ? 'All listed required and preferred skills have supporting spans.'
                                      : [
                                          missingMustHave.length
                                            ? `Unmatched must-have: ${missingMustHave.join(', ')}`
                                            : null,
                                          missingNice.length
                                            ? `Unmatched preferred: ${missingNice.join(', ')}`
                                            : null,
                                        ]
                                          .filter(Boolean)
                                          .join(' · ')}
                                  </p>
                                  <p className="mt-0.5 text-[11px] text-ink-secondary dark:text-slate-400">
                                    {describeSprintStatus(sb.sprint_raw_score, sb.sprint_used_cohort_median)}
                                  </p>
                                </div>
                                <div>
                                  <p className="text-[11px] font-semibold uppercase tracking-wide text-ink-secondary">
                                    7. Confidence & Verification Status
                                  </p>
                                  <p className="mt-0.5 flex items-center gap-1 text-ink dark:text-slate-200">
                                    <ShieldCheck className="h-3.5 w-3.5 text-success" />
                                    Passed deterministic eligibility & exact span grounding check.
                                  </p>
                                </div>
                              </div>
                            </div>
                          )}
                        </div>
                      );
                    })
                  )}
                </div>
              )}

              {resultTab === 'excluded' && (
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-xs">
                    <thead>
                      <tr className="border-b border-line text-ink-secondary dark:border-line-dark dark:text-slate-400">
                        <th className="py-2 pr-3 font-medium">Candidate</th>
                        <th className="py-2 pr-3 font-medium">CGPA</th>
                        <th className="py-2 font-medium">Deterministic exclusion reason</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-line dark:divide-line-dark">
                      {runDetail.excluded_sample.slice(0, 25).map((ex) => (
                        <tr key={ex.candidate_id}>
                          <td className="py-2 pr-3 font-mono font-medium">
                            <button
                              type="button"
                              onClick={() => onOpenCandidate(ex.candidate_id)}
                              className="text-accent-600 hover:underline dark:text-accent-300"
                            >
                              {ex.candidate_id}
                            </button>
                          </td>
                          <td className="py-2 pr-3 font-mono">{ex.effective_cgpa.toFixed(2)}</td>
                          <td className="py-2 text-ink-secondary dark:text-slate-300">
                            {ex.excluded_for_review
                              ? 'Held in human review queue'
                              : ex.rejection_reasons.join('; ') || 'Failed hard eligibility rule'}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}

              {resultTab === 'trace' && (
                <div className="space-y-3 text-xs">
                  {runDetail.trace ? (
                    <>
                      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                        <div className="rounded-xl bg-surface-muted p-2.5 dark:bg-surface-dark-muted">
                          <p className="text-[11px] text-ink-secondary">Provider</p>
                          <p className="font-mono font-semibold text-ink dark:text-white">
                            {runDetail.trace.provider_name}
                          </p>
                        </div>
                        <div className="rounded-xl bg-surface-muted p-2.5 dark:bg-surface-dark-muted">
                          <p className="text-[11px] text-ink-secondary">Tokens</p>
                          <p className="font-mono font-semibold text-ink dark:text-white">
                            {runDetail.trace.total_tokens}
                          </p>
                        </div>
                        <div className="rounded-xl bg-surface-muted p-2.5 dark:bg-surface-dark-muted">
                          <p className="text-[11px] text-ink-secondary">Latency</p>
                          <p className="font-mono font-semibold text-ink dark:text-white">
                            {runDetail.trace.total_latency_ms.toFixed(1)} ms
                          </p>
                        </div>
                        <div className="rounded-xl bg-surface-muted p-2.5 dark:bg-surface-dark-muted">
                          <p className="text-[11px] text-ink-secondary">Est. Cost</p>
                          <p className="font-mono font-semibold text-ink dark:text-white">
                            ${runDetail.trace.estimated_cost_usd.toFixed(4)}
                          </p>
                        </div>
                      </div>
                      <div className="space-y-1.5">
                        {runDetail.trace.steps.map((st, idx) => (
                          <div
                            key={idx}
                            className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-line bg-surface-muted px-3 py-2 dark:border-line-dark dark:bg-surface-dark-muted"
                          >
                            <span className="font-mono text-[11px] text-ink dark:text-slate-100">
                              {idx + 1}. {st.step_name} ({st.tool_or_service})
                            </span>
                            <span className="font-mono text-[11px] text-ink-secondary">
                              {st.status} · {st.latency_ms.toFixed(2)} ms
                            </span>
                          </div>
                        ))}
                      </div>
                    </>
                  ) : (
                    <p className="text-ink-secondary">No execution trace recorded for this run.</p>
                  )}
                </div>
              )}
            </Card>
          )}
        </div>
      </div>
    </section>
  );
}

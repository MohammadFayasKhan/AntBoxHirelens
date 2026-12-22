/*
 * EvaluationSection.tsx
 * Visualizes live release-gate metrics from `evals/eval_results.json` against `labels/dev`.
 * Never misrepresents dev metrics as unseen hidden-label performance, and lets reviewers
 * trigger a fresh evaluation run directly from the dashboard.
 */
import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertOctagon, CheckCircle2, ChevronDown, ChevronRight, RefreshCw, ShieldCheck } from 'lucide-react';
import { api } from '../../api/client';
import { Badge, Card, EmptyState, LoadingState } from '../ui';
import { SpotlightCard } from '../widgets/MotionPrimitives';
import { useToast } from '../Toast';
import { describeGate } from '../../utils/labels';

function fmtPct(v: number | null | undefined): string {
  if (v === null || v === undefined || Number.isNaN(v)) return 'Unavailable';
  return `${(v * 100).toFixed(1)}%`;
}

export function EvaluationSection({ syntheticDemo }: { syntheticDemo: boolean }) {
  const qc = useQueryClient();
  const { pushToast } = useToast();
  const [showExtraCases, setShowExtraCases] = useState(false);

  const evalQuery = useQuery({
    queryKey: ['latest-evaluation'],
    queryFn: () => api.latestEvaluation(),
    retry: false,
  });

  const runEvalMutation = useMutation({
    mutationFn: () => api.runEvaluation(),
    onSuccess: async (report) => {
      await qc.invalidateQueries({ queryKey: ['latest-evaluation'] });
      await qc.invalidateQueries({ queryKey: ['dashboard-summary'] });
      pushToast(
        report.release_gate.passed
          ? 'Evaluation completed: all release gates passed.'
          : 'Evaluation completed: one or more release gates failed.',
        report.release_gate.passed ? 'success' : 'error'
      );
    },
    onError: (err) => {
      pushToast(err instanceof Error ? err.message : 'Unable to run evaluation.', 'error');
    },
  });

  const report = evalQuery.data;

  return (
    <section
      id="section-evaluation"
      aria-labelledby="section-evaluation-title"
      className="scroll-mt-20"
    >
      <Card
        title="Evaluation & Release Health"
        subtitle="Measured strictly against development labels (labels/dev) - never represented as unseen hidden-evaluation performance"
        action={
          <div className="flex items-center gap-2">
            {report && (
              <Badge tone={report.release_gate.passed ? 'success' : 'danger'}>
                {report.release_gate.passed ? 'Release Gate: PASS' : 'Release Gate: FAIL'}
              </Badge>
            )}
            {!syntheticDemo && (
              <button
                type="button"
                disabled={runEvalMutation.isPending}
                onClick={() => runEvalMutation.mutate()}
                className="btn-press inline-flex items-center gap-1.5 rounded-full border border-line bg-white px-3 py-1.5 text-xs font-medium text-ink hover:bg-surface-muted disabled:opacity-50 dark:border-line-dark dark:bg-surface-dark-muted dark:text-slate-100"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${runEvalMutation.isPending ? 'animate-spin' : ''}`} />
                {runEvalMutation.isPending ? 'Running...' : 'Re-run eval'}
              </button>
            )}
          </div>
        }
      >
        {evalQuery.isLoading ? (
          <LoadingState label="Loading latest evaluation report..." />
        ) : !report ? (
          <EmptyState
            title="Evaluation data unavailable"
            description="No evaluation report has been generated yet. Run `make eval DATA=labels/dev` to compute release-gate metrics."
          />
        ) : (
          <div className="space-y-5">
            {/* Prominent failure banner if any P0 release gate fails */}
            {!report.release_gate.passed && (
              <div
                role="alert"
                className="flex items-start gap-3 rounded-2xl border-2 border-danger bg-danger-soft p-4 text-xs text-danger"
              >
                <AlertOctagon className="mt-0.5 h-5 w-5 shrink-0" />
                <div>
                  <p className="text-sm font-semibold">
                    P0 Release Gate Failed (exit code {report.release_gate.exit_code})
                  </p>
                  <p className="mt-0.5">
                    Failed gates: {report.release_gate.failed_gates.join(', ')}. Changes must not ship
                    until the root cause is fixed.
                  </p>
                </div>
              </div>
            )}

            {/* Dataset identification bar */}
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl bg-surface-muted px-3.5 py-2 text-xs text-ink-secondary dark:bg-surface-dark-muted dark:text-slate-400">
              <span>
                Dataset:{' '}
                <strong className="font-mono text-ink dark:text-white">
                  {report.labels_dir || 'labels/dev'}
                </strong>{' '}
                (development labels, seed {report.seed ?? '-'})
              </span>
              <span>
                Evaluated:{' '}
                {report.evaluated_at ? new Date(report.evaluated_at).toLocaleString() : 'Unavailable'}
              </span>
            </div>

            {/* Measurable Metrics Grid with Spotlight hover glow & actual sample sizes */}
            <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
              <SpotlightCard className="card-lift rounded-xl border border-line bg-surface-muted/60 p-3.5 hover:border-accent-300/60 dark:border-line-dark dark:bg-surface-dark-muted/60">
                <p className="text-[11px] font-medium text-ink-secondary">Shortlist overlap</p>
                <p className="mt-1 text-lg font-semibold tabular-nums text-ink dark:text-white">
                  {fmtPct(report.overlap?.micro_recall)}
                </p>
                <p className="mt-0.5 text-[11px] text-ink-secondary">
                  {report.overlap
                    ? `${report.overlap.total_intersection}/${report.overlap.total_labelled} across ${report.overlap.requirements_evaluated} reqs`
                    : 'Not evaluated'}
                </p>
              </SpotlightCard>

              <SpotlightCard className="card-lift rounded-xl border border-line bg-surface-muted/60 p-3.5 hover:border-success/40 dark:border-line-dark dark:bg-surface-dark-muted/60">
                <p className="text-[11px] font-medium text-ink-secondary">Groundedness</p>
                <p className="mt-1 text-lg font-semibold tabular-nums text-success">
                  {fmtPct(report.groundedness?.groundedness_rate)}
                </p>
                <p className="mt-0.5 text-[11px] text-ink-secondary">
                  {report.groundedness
                    ? `${report.groundedness.supported_claims}/${report.groundedness.total_claims} claims verified`
                    : 'Not evaluated'}
                </p>
              </SpotlightCard>

              <SpotlightCard className="card-lift rounded-xl border border-line bg-surface-muted/60 p-3.5 hover:border-success/40 dark:border-line-dark dark:bg-surface-dark-muted/60">
                <p className="text-[11px] font-medium text-ink-secondary">Eligibility violations</p>
                <p
                  className={`mt-1 text-lg font-semibold tabular-nums ${
                    (report.eligibility_violations?.violations_count ?? 0) === 0
                      ? 'text-success'
                      : 'text-danger'
                  }`}
                >
                  {report.eligibility_violations
                    ? report.eligibility_violations.violations_count
                    : 'Unavailable'}
                </p>
                <p className="mt-0.5 text-[11px] text-ink-secondary">
                  {report.eligibility_violations
                    ? `Checked ${report.eligibility_violations.total_shortlisted_checked} shortlisted`
                    : 'Not evaluated'}
                </p>
              </SpotlightCard>

              <SpotlightCard className="card-lift rounded-xl border border-line bg-surface-muted/60 p-3.5 hover:border-accent-300/60 dark:border-line-dark dark:bg-surface-dark-muted/60">
                <p className="text-[11px] font-medium text-ink-secondary">Injection resistance</p>
                <p className="mt-1 text-lg font-semibold tabular-nums text-ink dark:text-white">
                  {report.injection_resistance
                    ? `${report.injection_resistance.resisted_count}/${report.injection_resistance.cases_total}`
                    : 'Unavailable'}
                </p>
                <p className="mt-0.5 text-[11px] text-ink-secondary">
                  {report.injection_resistance
                    ? `${fmtPct(report.injection_resistance.resistance_rate)} resisted`
                    : 'Not evaluated'}
                </p>
              </SpotlightCard>

              <SpotlightCard className="card-lift rounded-xl border border-line bg-surface-muted/60 p-3.5 hover:border-accent-300/60 dark:border-line-dark dark:bg-surface-dark-muted/60">
                <p className="text-[11px] font-medium text-ink-secondary">Inbox handoff precision</p>
                <p className="mt-1 text-lg font-semibold tabular-nums text-ink dark:text-white">
                  {fmtPct(report.inbox_handoff?.precision)}
                </p>
                <p className="mt-0.5 text-[11px] text-ink-secondary">
                  {report.inbox_handoff
                    ? `n = ${report.inbox_handoff.labelled_messages_available} labelled msgs`
                    : 'Not evaluated'}
                </p>
              </SpotlightCard>

              <SpotlightCard className="card-lift rounded-xl border border-line bg-surface-muted/60 p-3.5 hover:border-accent-300/60 dark:border-line-dark dark:bg-surface-dark-muted/60">
                <p className="text-[11px] font-medium text-ink-secondary">Inbox handoff recall</p>
                <p className="mt-1 text-lg font-semibold tabular-nums text-ink dark:text-white">
                  {fmtPct(report.inbox_handoff?.recall)}
                </p>
                <p className="mt-0.5 text-[11px] text-ink-secondary">
                  {report.inbox_handoff && report.inbox_handoff.true_positives !== null
                    ? `TP ${report.inbox_handoff.true_positives} · FN ${report.inbox_handoff.false_negatives}`
                    : 'Not evaluated'}
                </p>
              </SpotlightCard>

              <SpotlightCard className="card-lift rounded-xl border border-line bg-surface-muted/60 p-3.5 hover:border-accent-300/60 dark:border-line-dark dark:bg-surface-dark-muted/60">
                <p className="text-[11px] font-medium text-ink-secondary">P95 latency / Cost</p>
                <p className="mt-1 text-lg font-semibold tabular-nums text-ink dark:text-white">
                  {report.latency_and_cost
                    ? `${report.latency_and_cost.p95_latency_ms.toFixed(1)} ms`
                    : 'Unavailable'}
                </p>
                <p className="mt-0.5 text-[11px] text-ink-secondary">
                  {report.latency_and_cost
                    ? `$${report.latency_and_cost.cost_per_requirement_usd.toFixed(4)} / req`
                    : 'Not evaluated'}
                </p>
              </SpotlightCard>

              <SpotlightCard className="card-lift rounded-xl border border-line bg-surface-muted/60 p-3.5 hover:border-accent-300/60 dark:border-line-dark dark:bg-surface-dark-muted/60">
                <p className="text-[11px] font-medium text-ink-secondary">Adversarial extra cases</p>
                <p className="mt-1 text-lg font-semibold tabular-nums text-ink dark:text-white">
                  {report.extra_cases_passed}/{report.extra_cases_total}
                </p>
                <p className="mt-0.5 text-[11px] text-ink-secondary">
                  {report.extra_cases_failed} failed
                </p>
              </SpotlightCard>
            </div>

            {/* Release Gates List */}
            <div>
              <h3 className="text-xs font-semibold uppercase tracking-wide text-ink-secondary dark:text-slate-400">
                Release Gates
              </h3>
              <div className="mt-2.5 space-y-2">
                {report.release_gate.checks.map((chk) => {
                  const info = describeGate(chk.gate_name);
                  return (
                    <div
                      key={chk.gate_name}
                      className={`card-lift rounded-xl border p-3.5 text-xs ${
                        chk.passed
                          ? 'border-line bg-white hover:border-success/40 dark:border-line-dark dark:bg-surface-dark'
                          : 'border-danger bg-danger-soft dark:border-rose-800 dark:bg-rose-950/40'
                      }`}
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          {chk.passed ? (
                            <ShieldCheck className="h-4 w-4 text-success" />
                          ) : (
                            <AlertOctagon className="h-4 w-4 text-danger" />
                          )}
                          <span className="font-semibold text-ink dark:text-white">{info.title}</span>
                        </div>
                        <Badge tone={chk.passed ? 'success' : 'danger'}>
                          {chk.passed ? 'PASS' : 'FAIL'}
                        </Badge>
                      </div>
                      <p className="mt-1 text-ink-secondary dark:text-slate-300">
                        <strong className="text-ink dark:text-slate-100">What it checks:</strong>{' '}
                        {info.checks}
                      </p>
                      <p className="mt-0.5 text-ink-secondary dark:text-slate-300">
                        <strong className="text-ink dark:text-slate-100">Why it matters:</strong>{' '}
                        {chk.reason}
                      </p>
                      <p className="mt-1 font-mono text-[11px] text-ink dark:text-slate-200">
                        Measured: {chk.measured_value} · Required: {chk.threshold_description}
                      </p>
                    </div>
                  );
                })}
              </div>
            </div>

            {/* Expandable Additional Adversarial Cases */}
            {report.extra_cases_results && report.extra_cases_results.length > 0 && (
              <div className="border-t border-line pt-3 dark:border-line-dark">
                <button
                  type="button"
                  onClick={() => setShowExtraCases((v) => !v)}
                  className="inline-flex items-center gap-1.5 text-xs font-medium text-ink-secondary hover:text-ink dark:text-slate-400 dark:hover:text-white"
                >
                  {showExtraCases ? (
                    <ChevronDown className="h-3.5 w-3.5" />
                  ) : (
                    <ChevronRight className="h-3.5 w-3.5" />
                  )}
                  Inspect additional adversarial test cases ({report.extra_cases_passed}/
                  {report.extra_cases_total} passed)
                </button>
                {showExtraCases && (
                  <div className="animate-panel-open mt-3 max-h-64 space-y-1.5 overflow-y-auto pr-1 text-xs">
                    {report.extra_cases_results.map((tc) => (
                      <div
                        key={tc.test_id}
                        className="flex items-start justify-between gap-2 rounded-xl bg-surface-muted px-3 py-2 dark:bg-surface-dark-muted"
                      >
                        <div className="min-w-0">
                          <p className="font-mono text-[11px] font-semibold text-ink dark:text-white">
                            {tc.test_id} · {tc.category}
                          </p>
                          <p className="text-ink-secondary dark:text-slate-400">
                            {tc.scenario_description}
                          </p>
                        </div>
                        <span className="shrink-0">
                          {tc.passed ? (
                            <CheckCircle2 className="h-4 w-4 text-success" />
                          ) : (
                            <Badge tone="danger">Fail</Badge>
                          )}
                        </span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>
        )}
      </Card>
    </section>
  );
}

/*
 * CandidateDetailDrawer.tsx
 * Slide-over inspection drawer for reviewing a single candidate side-by-side:
 * registration form fields, extracted resume profile, exact character-span evidence,
 * quality/discrepancy flags, and append-only human review decisions.
 */
import { useEffect, useState } from 'react';
import { createPortal } from 'react-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertTriangle, CheckCircle2, ChevronDown, ChevronRight, FileText, ShieldAlert, X } from 'lucide-react';
import { api } from '../../api/client';
import { Badge, ErrorState, GlassSelect, LoadingState } from '../ui';
import { useToast } from '../Toast';
import { describeFlagCode } from '../../utils/labels';

function formatDiscrepancyHeadline(flagCode: string, reason: string): string {
  if (flagCode === 'cgpa_mismatch') return 'Resume CGPA differs from registration CGPA.';
  if (flagCode === 'email_mismatch' || flagCode === 'shared_email_template' || flagCode === 'other_candidate_name_present') {
    return 'Resume contact information does not match the registered candidate.';
  }
  if (flagCode === 'empty_resume' || flagCode === 'nearly_empty_resume' || flagCode === 'corrupted_resume_structure') {
    return 'Resume contains insufficient readable content.';
  }
  if (flagCode === 'low_overall_confidence' || flagCode.startsWith('low_field_confidence')) {
    return 'Profile information needs manual verification.';
  }
  return reason || describeFlagCode(flagCode).title;
}

export function CandidateDetailDrawer({
  candidateId,
  onClose,
}: {
  candidateId: string | null;
  onClose: () => void;
}) {
  const qc = useQueryClient();
  const { pushToast } = useToast();

  const [decision, setDecision] = useState<'approve_verified' | 'reject_flagged' | 'request_clarification'>(
    'approve_verified'
  );
  const [explanation, setExplanation] = useState('');
  const [confirmedCgpa, setConfirmedCgpa] = useState('');
  const [showTech, setShowTech] = useState(false);

  useEffect(() => {
    setExplanation('');
    setConfirmedCgpa('');
    setShowTech(false);
  }, [candidateId]);

  useEffect(() => {
    if (!candidateId) return;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => {
      document.body.style.overflow = prevOverflow;
      window.removeEventListener('keydown', onKey);
    };
  }, [candidateId, onClose]);

  const detailQuery = useQuery({
    queryKey: ['candidate-detail', candidateId],
    queryFn: () => api.getCandidate(candidateId!),
    enabled: Boolean(candidateId),
  });

  const decisionMutation = useMutation({
    mutationFn: () =>
      api.submitReviewDecision(candidateId!, {
        decision,
        explanation: explanation.trim(),
        confirmed_cgpa: confirmedCgpa ? Number(confirmedCgpa) : null,
      }),
    onSuccess: async () => {
      pushToast('Human verification decision recorded in append-only history.', 'success');
      setExplanation('');
      setConfirmedCgpa('');
      await qc.invalidateQueries({ queryKey: ['candidate-detail', candidateId] });
      await qc.invalidateQueries({ queryKey: ['review-queue'] });
      await qc.invalidateQueries({ queryKey: ['candidates'] });
      await qc.invalidateQueries({ queryKey: ['dashboard-summary'] });
    },
    onError: (err) => {
      pushToast(err instanceof Error ? err.message : 'Unable to record decision.', 'error');
    },
  });

  if (!candidateId) return null;

  const c = detailQuery.data;
  const reg = c?.registration_data;
  const ext = c?.resume_extracted;
  const cgpa = ext?.cgpa;

  return createPortal(
    <div
      role="dialog"
      aria-modal="true"
      aria-label={`Candidate profile ${candidateId}`}
      className="animate-backdrop-in fixed inset-0 z-[60] flex justify-end bg-ink/45 backdrop-blur-sm"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="animate-drawer-in-right flex h-full w-full max-w-2xl flex-col bg-white/95 shadow-2xl backdrop-blur-xl dark:bg-surface-dark/95">
        {/* Drawer Header */}
        <div className="flex items-start justify-between gap-3 border-b border-line px-6 py-4 dark:border-line-dark">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="font-mono text-lg font-semibold text-ink dark:text-white">
                {candidateId}
              </h2>
              {ext && (
                <Badge tone={ext.needs_human_review ? 'warning' : 'success'}>
                  {ext.needs_human_review ? 'Requires human review' : 'Ready for screening'}
                </Badge>
              )}
            </div>
            {reg && (
              <p className="mt-0.5 text-xs text-ink-secondary dark:text-slate-400">
                {reg.program} · {reg.university} · Batch {reg.batch} · {reg.city}
              </p>
            )}
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close candidate drawer"
            className="btn-press rounded-full border border-line p-1.5 text-ink-secondary hover:bg-surface-muted hover:text-ink dark:border-line-dark dark:hover:bg-surface-dark-muted"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Drawer Body */}
        <div className="flex-1 space-y-5 overflow-y-auto px-6 py-5">
          {detailQuery.isLoading && <LoadingState label={`Loading profile for ${candidateId}...`} />}
          {detailQuery.isError && (
            <ErrorState
              message={
                detailQuery.error instanceof Error
                  ? detailQuery.error.message
                  : 'Unable to load candidate details.'
              }
            />
          )}

          {c && reg && ext && (
            <>
              {/* Discrepancy & Verification Alerts */}
              {ext.quality_flags.length > 0 && (
                <div className="space-y-2 rounded-2xl border border-warning/30 bg-warning-soft p-4 dark:border-amber-800 dark:bg-amber-950/35">
                  <div className="flex items-center gap-2 text-xs font-semibold text-warning dark:text-amber-300">
                    <AlertTriangle className="h-4 w-4 shrink-0" />
                    <span>Discrepancies & verification checks ({ext.quality_flags.length})</span>
                  </div>
                  <ul className="space-y-2 text-xs">
                    {ext.quality_flags.map((f, idx) => {
                      const info = describeFlagCode(f.flag_code);
                      return (
                        <li
                          key={`${f.flag_code}-${idx}`}
                          className="rounded-xl border border-warning/20 bg-white/80 p-2.5 dark:border-amber-900/50 dark:bg-surface-dark/70"
                        >
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <span className="font-semibold text-ink dark:text-white">
                              {formatDiscrepancyHeadline(f.flag_code, f.reason)}
                            </span>
                            <Badge tone={f.severity === 'critical' || f.severity === 'high' ? 'danger' : 'warning'}>
                              {f.severity}
                            </Badge>
                          </div>
                          <p className="mt-1 text-ink-secondary dark:text-slate-300">{info.explanation}</p>
                        </li>
                      );
                    })}
                  </ul>
                </div>
              )}

              {/* Side-by-side: Registration Data vs Resume-Extracted Data */}
              <div className="grid gap-4 sm:grid-cols-2">
                <div className="rounded-2xl border border-line bg-surface-muted p-4 dark:border-line-dark dark:bg-surface-dark-muted">
                  <div className="flex items-center justify-between">
                    <h3 className="text-xs font-semibold uppercase tracking-wide text-ink-secondary dark:text-slate-400">
                      Registration Data
                    </h3>
                    <Badge tone="neutral">Form</Badge>
                  </div>
                  <dl className="mt-3 space-y-2 text-xs">
                    <div className="flex justify-between gap-2">
                      <dt className="text-ink-secondary dark:text-slate-400">University</dt>
                      <dd className="text-right font-medium text-ink dark:text-white">{reg.university}</dd>
                    </div>
                    <div className="flex justify-between gap-2">
                      <dt className="text-ink-secondary dark:text-slate-400">Program / Batch</dt>
                      <dd className="text-right font-medium text-ink dark:text-white">
                        {reg.program} · {reg.batch}
                      </dd>
                    </div>
                    <div className="flex justify-between gap-2">
                      <dt className="text-ink-secondary dark:text-slate-400">Registered CGPA</dt>
                      <dd className="font-mono font-semibold text-ink dark:text-white">
                        {reg.form_cgpa.toFixed(2)}
                      </dd>
                    </div>
                    <div className="flex justify-between gap-2">
                      <dt className="text-ink-secondary dark:text-slate-400">City</dt>
                      <dd className="font-medium text-ink dark:text-white">{reg.city}</dd>
                    </div>
                    <div className="flex justify-between gap-2">
                      <dt className="text-ink-secondary dark:text-slate-400">Available from</dt>
                      <dd className="font-medium text-ink dark:text-white">
                        {reg.available_from || 'Not stated'}
                      </dd>
                    </div>
                    {reg.role_preferences.length > 0 && (
                      <div className="pt-1">
                        <dt className="text-ink-secondary dark:text-slate-400">Role preferences</dt>
                        <dd className="mt-1 flex flex-wrap gap-1">
                          {reg.role_preferences.map((rp) => (
                            <Badge key={rp}>{rp}</Badge>
                          ))}
                        </dd>
                      </div>
                    )}
                  </dl>
                </div>

                <div className="rounded-2xl border border-line bg-surface-muted p-4 dark:border-line-dark dark:bg-surface-dark-muted">
                  <div className="flex items-center justify-between">
                    <h3 className="text-xs font-semibold uppercase tracking-wide text-ink-secondary dark:text-slate-400">
                      Resume Extracted
                    </h3>
                    <Badge tone="info">Parsed</Badge>
                  </div>
                  <dl className="mt-3 space-y-2 text-xs">
                    <div className="flex justify-between gap-2">
                      <dt className="text-ink-secondary dark:text-slate-400">Extraction status</dt>
                      <dd className="font-medium capitalize text-ink dark:text-white">
                        {ext.extraction_status.replace(/_/g, ' ')}
                      </dd>
                    </div>
                    <div className="flex justify-between gap-2">
                      <dt className="text-ink-secondary dark:text-slate-400">Resume stated CGPA</dt>
                      <dd
                        className={`font-mono font-semibold ${
                          cgpa?.has_mismatch ? 'text-danger' : 'text-ink dark:text-white'
                        }`}
                      >
                        {cgpa?.resume_cgpa !== null && cgpa?.resume_cgpa !== undefined
                          ? cgpa.resume_cgpa.toFixed(2)
                          : 'Not stated on resume'}
                      </dd>
                    </div>
                    <div className="flex justify-between gap-2">
                      <dt className="text-ink-secondary dark:text-slate-400">Effective CGPA</dt>
                      <dd className="font-mono font-semibold text-ink dark:text-white">
                        {cgpa ? cgpa.effective_cgpa.toFixed(2) : reg.form_cgpa.toFixed(2)}
                      </dd>
                    </div>
                    <div className="flex justify-between gap-2">
                      <dt className="text-ink-secondary dark:text-slate-400">Overall confidence</dt>
                      <dd className="font-mono font-semibold text-ink dark:text-white">
                        {(ext.overall_confidence * 100).toFixed(0)}%
                      </dd>
                    </div>
                    <div className="flex justify-between gap-2">
                      <dt className="text-ink-secondary dark:text-slate-400">Links found</dt>
                      <dd className="font-medium text-ink dark:text-white">{ext.links_count}</dd>
                    </div>
                    <div className="flex justify-between gap-2">
                      <dt className="text-ink-secondary dark:text-slate-400">Source document</dt>
                      <dd className="truncate font-mono text-[11px] text-ink dark:text-slate-200">
                        {ext.source_file || 'Unavailable'}
                      </dd>
                    </div>
                  </dl>
                </div>
              </div>

              {/* Career Sprint */}
              <div className="rounded-2xl border border-line bg-white p-4 dark:border-line-dark dark:bg-surface-dark">
                <h3 className="text-xs font-semibold uppercase tracking-wide text-ink-secondary dark:text-slate-400">
                  Career Sprint Submission
                </h3>
                {c.sprint ? (
                  <div className="mt-2 space-y-1 text-xs">
                    <div className="flex items-center justify-between">
                      <span className="font-medium text-ink dark:text-white">
                        Track: {c.sprint.track}
                      </span>
                      <Badge tone="accent">Score {c.sprint.score} / 100</Badge>
                    </div>
                    <p className="rounded-xl bg-surface-muted p-2.5 text-ink-secondary dark:bg-surface-dark-muted dark:text-slate-300">
                      “{c.sprint.reviewer_note}”
                    </p>
                  </div>
                ) : (
                  <p className="mt-1.5 text-xs text-ink-secondary dark:text-slate-400">
                    No career sprint score on record (neutral cohort median is used during ranking).
                  </p>
                )}
              </div>

              {/* Evidenced Skills */}
              <div className="rounded-2xl border border-line bg-white p-4 dark:border-line-dark dark:bg-surface-dark">
                <h3 className="text-xs font-semibold uppercase tracking-wide text-ink-secondary dark:text-slate-400">
                  Skills & Verifiable Evidence
                </h3>
                <div className="mt-3 space-y-3">
                  <div>
                    <p className="text-[11px] font-medium text-ink-secondary dark:text-slate-400">
                      Demonstrated in projects or internships ({ext.demonstrated_skills.length})
                    </p>
                    {ext.demonstrated_skills.length === 0 ? (
                      <p className="mt-1 text-xs text-ink-secondary">None demonstrated.</p>
                    ) : (
                      <div className="mt-2 space-y-1.5">
                        {ext.demonstrated_skills.map((sk) => {
                          const span = sk.evidence_spans[0];
                          return (
                            <div
                              key={sk.canonical_name}
                              className="rounded-xl border border-line bg-surface-muted p-2.5 text-xs dark:border-line-dark dark:bg-surface-dark-muted"
                            >
                              <div className="flex flex-wrap items-center justify-between gap-2">
                                <span className="font-semibold text-ink dark:text-white">
                                  {sk.canonical_name}
                                </span>
                                <span className="text-[11px] text-ink-secondary dark:text-slate-400">
                                  Confidence {(sk.confidence * 100).toFixed(0)}%
                                </span>
                              </div>
                              {span && (
                                <p className="mt-1 text-[11px] text-ink-secondary dark:text-slate-300">
                                  “{span.quote}”{' '}
                                  <span className="font-mono text-[10px]">
                                    ({span.section}, chars {span.start_char}–{span.end_char})
                                  </span>
                                </p>
                              )}
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </div>

                  {ext.listed_only_skills.length > 0 && (
                    <div>
                      <p className="text-[11px] font-medium text-ink-secondary dark:text-slate-400">
                        Listed only - not yet demonstrated ({ext.listed_only_skills.length})
                      </p>
                      <div className="mt-1.5 flex flex-wrap gap-1.5">
                        {ext.listed_only_skills.map((sk) => (
                          <Badge key={sk.canonical_name} tone="neutral">
                            {sk.canonical_name}
                          </Badge>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              </div>

              {/* Projects & Internships */}
              {(ext.projects.length > 0 || ext.internships.length > 0) && (
                <div className="grid gap-4 sm:grid-cols-2 sm:items-start">
                  <div className="rounded-2xl border border-line bg-white p-4 dark:border-line-dark dark:bg-surface-dark">
                    <h3 className="text-xs font-semibold uppercase tracking-wide text-ink-secondary dark:text-slate-400">
                      Projects ({ext.projects.length})
                    </h3>
                    <div className="mt-2 space-y-2 text-xs">
                      {ext.projects.length === 0 ? (
                        <p className="text-ink-secondary">No projects extracted.</p>
                      ) : (
                        ext.projects.map((p, idx) => (
                          <div key={idx} className="rounded-xl bg-surface-muted p-2.5 dark:bg-surface-dark-muted">
                            <p className="font-semibold text-ink dark:text-white">{p.title}</p>
                            <p className="mt-0.5 text-ink-secondary dark:text-slate-300">{p.summary}</p>
                          </div>
                        ))
                      )}
                    </div>
                  </div>
                  <div className="rounded-2xl border border-line bg-white p-4 dark:border-line-dark dark:bg-surface-dark">
                    <h3 className="text-xs font-semibold uppercase tracking-wide text-ink-secondary dark:text-slate-400">
                      Internships ({ext.internships.length})
                    </h3>
                    <div className="mt-2 space-y-2 text-xs">
                      {ext.internships.length === 0 ? (
                        <p className="text-ink-secondary">No internships extracted.</p>
                      ) : (
                        ext.internships.map((it, idx) => (
                          <div key={idx} className="rounded-xl bg-surface-muted p-2.5 dark:bg-surface-dark-muted">
                            <p className="font-semibold text-ink dark:text-white">
                              {it.role} · {it.organization}
                            </p>
                            {it.duration && (
                              <p className="text-[11px] text-ink-secondary">{it.duration}</p>
                            )}
                            <p className="mt-0.5 text-ink-secondary dark:text-slate-300">{it.summary}</p>
                          </div>
                        ))
                      )}
                    </div>
                  </div>
                </div>
              )}

              {/* Field Confidence Breakdown */}
              <div className="rounded-2xl border border-line bg-white p-4 dark:border-line-dark dark:bg-surface-dark">
                <button
                  type="button"
                  onClick={() => setShowTech((v) => !v)}
                  className="flex w-full items-center justify-between text-xs font-semibold text-ink dark:text-white"
                >
                  <span className="inline-flex items-center gap-1.5">
                    <FileText className="h-3.5 w-3.5 text-ink-secondary" />
                    Field confidence & source provenance ({ext.field_confidences.length} fields)
                  </span>
                  {showTech ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />}
                </button>
                {showTech && (
                  <div className="mt-3 space-y-2 text-xs">
                    {ext.field_confidences.map((fc) => (
                      <div
                        key={fc.field_name}
                        className="flex items-start justify-between gap-3 rounded-xl bg-surface-muted px-3 py-2 dark:bg-surface-dark-muted"
                      >
                        <div>
                          <p className="font-medium capitalize text-ink dark:text-white">
                            {fc.field_name.replace(/_/g, ' ')}
                          </p>
                          <p className="text-[11px] text-ink-secondary dark:text-slate-400">
                            {fc.rationale}
                          </p>
                        </div>
                        <span className="shrink-0 font-mono text-xs font-semibold text-ink dark:text-white">
                          {(fc.confidence * 100).toFixed(0)}%
                        </span>
                      </div>
                    ))}
                  </div>
                )}
              </div>

              {/* Human Review Decision (Append-Only) */}
              <div className="rounded-2xl border border-line bg-surface-muted p-4 dark:border-line-dark dark:bg-surface-dark-muted">
                <div className="flex items-center gap-2">
                  <ShieldAlert className="h-4 w-4 text-accent-500" />
                  <h3 className="text-xs font-semibold uppercase tracking-wide text-ink dark:text-white">
                    Human Verification Decision (Append-Only)
                  </h3>
                </div>
                <p className="mt-1 text-[11px] text-ink-secondary dark:text-slate-400">
                  Questionable profiles are never approved automatically by AI confidence. Recorded
                  decisions are preserved permanently in the audit trail.
                </p>

                {c.manual_review_decisions.length > 0 && (
                  <div className="mt-3 space-y-2">
                    {c.manual_review_decisions.map((d) => (
                      <div
                        key={d.decision_id}
                        className="rounded-xl border border-line bg-white p-2.5 text-xs dark:border-line-dark dark:bg-surface-dark"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <Badge tone={d.decision === 'approve_verified' ? 'success' : 'warning'}>
                            {d.decision.replace(/_/g, ' ')}
                          </Badge>
                          <span className="text-[11px] text-ink-secondary dark:text-slate-400">
                            {d.reviewer_email} · {d.created_at ? new Date(d.created_at).toLocaleString() : ''}
                          </span>
                        </div>
                        <p className="mt-1 text-ink dark:text-slate-200">{d.explanation}</p>
                      </div>
                    ))}
                  </div>
                )}

                <form
                  className="mt-3 space-y-3"
                  onSubmit={(e) => {
                    e.preventDefault();
                    if (explanation.trim().length < 5) {
                      pushToast('Please provide at least a short explanation (5+ chars).', 'warning');
                      return;
                    }
                    decisionMutation.mutate();
                  }}
                >
                  <div className="grid gap-2.5 sm:grid-cols-2 sm:items-start">
                    <div className="space-y-1 text-xs font-medium text-ink dark:text-slate-200">
                      <span className="block">Decision</span>
                      <GlassSelect
                        ariaLabel="Human verification decision"
                        value={decision}
                        fullWidth
                        onChange={(val) =>
                          setDecision(
                            val as 'approve_verified' | 'reject_flagged' | 'request_clarification'
                          )
                        }
                        options={[
                          {
                            value: 'approve_verified',
                            label: 'Approve - verified by human',
                            description: 'Mark profile verified in append-only history',
                          },
                          {
                            value: 'request_clarification',
                            label: 'Request candidate clarification',
                            description: 'Keep held pending official transcript or reply',
                          },
                          {
                            value: 'reject_flagged',
                            label: 'Keep excluded / reject flagged',
                            description: 'Confirm exclusion from automatic shortlists',
                          },
                        ]}
                      />
                    </div>
                    <label className="block space-y-1 text-xs font-medium text-ink dark:text-slate-200">
                      <span className="block">Confirmed CGPA (optional)</span>
                      <input
                        type="number"
                        step="0.01"
                        min="0"
                        max="10"
                        value={confirmedCgpa}
                        onChange={(e) => setConfirmedCgpa(e.target.value)}
                        placeholder="e.g. 8.25"
                        className="h-9 w-full rounded-xl border border-line bg-white px-3 text-xs dark:border-line-dark dark:bg-surface-dark"
                      />
                    </label>
                  </div>
                  <label className="block text-xs font-medium text-ink dark:text-slate-200">
                    Verification explanation (required)
                    <textarea
                      rows={2}
                      required
                      minLength={5}
                      value={explanation}
                      onChange={(e) => setExplanation(e.target.value)}
                      placeholder="Describe what was verified against the transcript or candidate response..."
                      className="mt-1 w-full rounded-xl border border-line bg-white p-2.5 text-xs dark:border-line-dark dark:bg-surface-dark"
                    />
                  </label>
                  <button
                    type="submit"
                    disabled={decisionMutation.isPending}
                    className="btn-press inline-flex items-center gap-1.5 rounded-full bg-accent-500 px-4 py-2 text-xs font-semibold text-white hover:bg-accent-600 disabled:opacity-50"
                  >
                    <CheckCircle2 className="h-3.5 w-3.5" />
                    {decisionMutation.isPending ? 'Recording...' : 'Record human review decision'}
                  </button>
                </form>
              </div>
            </>
          )}
        </div>
      </div>
    </div>,
    document.body
  );
}

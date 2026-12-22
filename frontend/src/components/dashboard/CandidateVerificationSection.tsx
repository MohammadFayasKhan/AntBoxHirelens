/*
 * CandidateVerificationSection.tsx
 * Displays the deterministic human review queue and full candidate directory.
 * Shows a severity distribution bar (Critical / High / Warning), safe `Not stated`
 * formatting for missing resume CGPAs, and direct drawer inspection triggers.
 */
import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Search, ShieldAlert } from 'lucide-react';
import { api } from '../../api/client';
import { Badge, Card, EmptyState, ErrorState, GlassSelect, TableSkeleton } from '../ui';
import { describeFlagCode } from '../../utils/labels';

const PAGE_SIZE = 12;

export function CandidateVerificationSection({
  onOpenCandidate,
}: {
  onOpenCandidate: (candidateId: string) => void;
}) {
  const [tab, setTab] = useState<'review' | 'all'>('review');
  const [search, setSearch] = useState('');
  const [batchFilter, setBatchFilter] = useState('');
  const [locationFilter, setLocationFilter] = useState('');
  const [severityFilter, setSeverityFilter] = useState('');
  const [page, setPage] = useState(1);

  const reviewQuery = useQuery({
    queryKey: ['review-queue', '', severityFilter],
    queryFn: () => api.listReviewQueue('', severityFilter),
    enabled: tab === 'review',
  });

  const listQuery = useQuery({
    queryKey: ['candidates', search, batchFilter, locationFilter, '', 'candidate_id', 'asc'],
    queryFn: () =>
      api.listCandidates({
        search,
        batch: batchFilter,
        location: locationFilter,
        sort_by: 'candidate_id',
        sort_dir: 'asc',
      }),
    enabled: tab === 'all',
  });

  const reviewItems = reviewQuery.data?.items ?? [];
  const allItems = listQuery.data?.items ?? [];
  const totalPages = Math.max(
    1,
    Math.ceil((tab === 'review' ? reviewItems.length : allItems.length) / PAGE_SIZE)
  );
  const safePage = Math.min(page, totalPages);
  const startIdx = (safePage - 1) * PAGE_SIZE;

  return (
    <section
      id="section-candidate-verification"
      aria-labelledby="section-candidate-verification-title"
      className="scroll-mt-20"
    >
      <Card
        title="Candidate Verification & Profiles"
        subtitle="Click any candidate to inspect registration vs resume data, discrepancies, evidence spans and record append-only human decisions"
        action={
          <div
            role="tablist"
            aria-label="Candidate view"
            className="inline-flex rounded-full border border-line bg-surface-muted p-1 dark:border-line-dark dark:bg-surface-dark-muted"
          >
            <button
              type="button"
              role="tab"
              aria-selected={tab === 'review'}
              onClick={() => {
                setTab('review');
                setPage(1);
              }}
              className={`rounded-full px-3 py-1 text-xs font-medium ${
                tab === 'review'
                  ? 'bg-white text-ink shadow-pill dark:bg-surface-dark dark:text-white'
                  : 'text-ink-secondary hover:text-ink dark:text-slate-400'
              }`}
            >
              Needs Human Review ({reviewItems.length || '…'})
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={tab === 'all'}
              onClick={() => {
                setTab('all');
                setPage(1);
              }}
              className={`rounded-full px-3 py-1 text-xs font-medium ${
                tab === 'all'
                  ? 'bg-white text-ink shadow-pill dark:bg-surface-dark dark:text-white'
                  : 'text-ink-secondary hover:text-ink dark:text-slate-400'
              }`}
            >
              All Candidates
            </button>
          </div>
        }
      >
        {tab === 'review' ? (
          <div className="space-y-3">
            {/*
              * Compact Severity Distribution Bar:
              * Gives non-technical reviewers an instant visual breakdown of why
              * profiles are held for human inspection, with clickable filter chips.
              */}
            {reviewItems.length > 0 && (() => {
              const critical = reviewItems.filter((i) => i.highest_severity === 'critical').length;
              const high = reviewItems.filter((i) => i.highest_severity === 'high').length;
              const warning = reviewItems.length - critical - high;
              const total = Math.max(1, reviewItems.length);
              return (
                <div className="rounded-xl border border-line bg-surface-muted/60 p-3 dark:border-line-dark dark:bg-surface-dark-muted/60">
                  <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
                    <span className="font-semibold text-ink dark:text-white">
                      Review Queue Risk Split ({reviewItems.length})
                    </span>
                    <div className="flex flex-wrap items-center gap-2">
                      {[
                        { key: 'critical', label: `Critical ${critical}`, dot: 'bg-rose-500' },
                        { key: 'high', label: `High ${high}`, dot: 'bg-amber-500' },
                        { key: 'warning', label: `Warning ${warning}`, dot: 'bg-sky-500' },
                      ].map((chip) => (
                        <button
                          key={chip.key}
                          type="button"
                          onClick={() => {
                            setSeverityFilter((cur) => (cur === chip.key ? '' : chip.key));
                            setPage(1);
                          }}
                          className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-medium transition-all ${
                            severityFilter === chip.key
                              ? 'border-accent-400 bg-accent-50 text-accent-700 dark:bg-accent-700/25 dark:text-accent-200'
                              : 'border-line bg-white text-ink-secondary hover:text-ink dark:border-line-dark dark:bg-surface-dark dark:text-slate-300'
                          }`}
                        >
                          <span className={`h-1.5 w-1.5 rounded-full ${chip.dot}`} />
                          {chip.label}
                        </button>
                      ))}
                    </div>
                  </div>
                  <div className="mt-2 flex h-2 w-full overflow-hidden rounded-full bg-line/70 dark:bg-surface-dark">
                    <div
                      className="h-full bg-rose-500 transition-all duration-500"
                      style={{ width: `${(critical / total) * 100}%` }}
                    />
                    <div
                      className="h-full bg-amber-500 transition-all duration-500"
                      style={{ width: `${(high / total) * 100}%` }}
                    />
                    <div
                      className="h-full bg-sky-500 transition-all duration-500"
                      style={{ width: `${(warning / total) * 100}%` }}
                    />
                  </div>
                </div>
              );
            })()}

            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="inline-flex items-center gap-1.5 text-xs text-ink-secondary dark:text-slate-400">
                <ShieldAlert className="h-3.5 w-3.5 text-warning" />
                Questionable profiles are held out of automatic shortlists until verified by a human.
              </p>
              <GlassSelect
                ariaLabel="Filter review queue by severity"
                value={severityFilter}
                align="right"
                onChange={(val) => {
                  setSeverityFilter(val);
                  setPage(1);
                }}
                options={[
                  { value: '', label: 'All severities' },
                  { value: 'critical', label: 'Critical' },
                  { value: 'high', label: 'High' },
                  { value: 'warning', label: 'Warning' },
                ]}
              />
            </div>

            {reviewQuery.isLoading ? (
              <TableSkeleton rows={5} />
            ) : reviewQuery.isError ? (
              <ErrorState message="Unable to load human review queue." />
            ) : reviewItems.length === 0 ? (
              <EmptyState
                title="No profiles waiting for review"
                description="All extracted candidate profiles currently pass deterministic quality checks."
              />
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead>
                    <tr className="border-b border-line text-ink-secondary dark:border-line-dark dark:text-slate-400">
                      <th className="py-2 pr-3 font-medium">Candidate</th>
                      <th className="py-2 pr-3 font-medium">Severity</th>
                      <th className="py-2 pr-3 font-medium">CGPA (Form / Resume)</th>
                      <th className="py-2 pr-3 font-medium">Discrepancy / Reason</th>
                      <th className="py-2 pr-3 font-medium">Review Status</th>
                      <th className="py-2 text-right font-medium">Action</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-line dark:divide-line-dark">
                    {reviewItems.slice(startIdx, startIdx + PAGE_SIZE).map((item) => (
                      <tr
                        key={item.candidate_id}
                        className="hover:bg-surface-muted/60 dark:hover:bg-surface-dark-muted/60"
                      >
                        <td className="py-2.5 pr-3 font-mono font-semibold text-ink dark:text-white">
                          {item.candidate_id}
                        </td>
                        <td className="py-2.5 pr-3">
                          <Badge
                            tone={
                              item.highest_severity === 'critical' || item.highest_severity === 'high'
                                ? 'danger'
                                : 'warning'
                            }
                          >
                            {item.highest_severity}
                          </Badge>
                        </td>
                        <td className="py-2.5 pr-3 font-mono text-ink-secondary dark:text-slate-300">
                          {item.form_cgpa !== null ? item.form_cgpa.toFixed(2) : '-'} /{' '}
                          {item.resume_cgpa !== null ? item.resume_cgpa.toFixed(2) : 'Not stated'}
                        </td>
                        <td className="max-w-xs py-2.5 pr-3 text-ink-secondary dark:text-slate-300">
                          {item.flag_codes
                            .slice(0, 2)
                            .map((c) => describeFlagCode(c).title)
                            .join(' · ') || item.reasons[0]}
                        </td>
                        <td className="py-2.5 pr-3">
                          {item.latest_decision ? (
                            <Badge tone="success">
                              {item.latest_decision.decision.replace(/_/g, ' ')}
                            </Badge>
                          ) : (
                            <Badge tone="warning">Pending review</Badge>
                          )}
                        </td>
                        <td className="py-2.5 text-right">
                          <button
                            type="button"
                            onClick={() => onOpenCandidate(item.candidate_id)}
                            className="font-medium text-accent-600 hover:underline dark:text-accent-300"
                          >
                            Inspect & review
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        ) : (
          <div className="space-y-3">
            <div className="flex flex-wrap gap-2">
              <label className="relative flex flex-1 items-center min-w-[200px]">
                <Search className="pointer-events-none absolute left-3 h-3.5 w-3.5 text-ink-secondary" />
                <input
                  type="search"
                  value={search}
                  onChange={(e) => {
                    setSearch(e.target.value);
                    setPage(1);
                  }}
                  placeholder="Search by candidate ID, city, or program..."
                  className="w-full rounded-xl border border-line bg-surface-muted py-1.5 pl-8 pr-3 text-xs dark:border-line-dark dark:bg-surface-dark-muted"
                />
              </label>
              <GlassSelect
                ariaLabel="Filter by batch"
                value={batchFilter}
                align="right"
                onChange={(val) => {
                  setBatchFilter(val);
                  setPage(1);
                }}
                options={[
                  { value: '', label: 'All batches' },
                  ...(listQuery.data?.available_batches ?? []).map((b) => ({
                    value: String(b),
                    label: `Batch ${b}`,
                  })),
                ]}
              />
              <GlassSelect
                ariaLabel="Filter by location"
                value={locationFilter}
                align="right"
                onChange={(val) => {
                  setLocationFilter(val);
                  setPage(1);
                }}
                options={[
                  { value: '', label: 'All cities' },
                  ...(listQuery.data?.available_locations ?? []).map((loc) => ({
                    value: loc,
                    label: loc,
                  })),
                ]}
              />
            </div>

            {listQuery.isLoading ? (
              <TableSkeleton rows={5} />
            ) : listQuery.isError ? (
              <ErrorState message="Unable to load candidate list." />
            ) : allItems.length === 0 ? (
              <EmptyState title="No candidates found" description="Try adjusting your filters." />
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead>
                    <tr className="border-b border-line text-ink-secondary dark:border-line-dark dark:text-slate-400">
                      <th className="py-2 pr-3 font-medium">Candidate</th>
                      <th className="py-2 pr-3 font-medium">Batch / City</th>
                      <th className="py-2 pr-3 font-medium">CGPA (Form / Eff.)</th>
                      <th className="py-2 pr-3 font-medium">Skills</th>
                      <th className="py-2 pr-3 font-medium">Confidence</th>
                      <th className="py-2 pr-3 font-medium">Status</th>
                      <th className="py-2 text-right font-medium">Profile</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-line dark:divide-line-dark">
                    {allItems.slice(startIdx, startIdx + PAGE_SIZE).map((cand) => (
                      <tr
                        key={cand.candidate_id}
                        className="hover:bg-surface-muted/60 dark:hover:bg-surface-dark-muted/60"
                      >
                        <td className="py-2.5 pr-3 font-mono font-semibold text-ink dark:text-white">
                          {cand.candidate_id}
                        </td>
                        <td className="py-2.5 pr-3 text-ink-secondary dark:text-slate-300">
                          {cand.batch} · {cand.city}
                        </td>
                        <td className="py-2.5 pr-3 font-mono">
                          {cand.form_cgpa.toFixed(2)} / {cand.effective_cgpa.toFixed(2)}
                          {cand.cgpa_mismatch && (
                            <span className="ml-1.5 text-[10px] font-sans font-semibold text-danger">
                              mismatch
                            </span>
                          )}
                        </td>
                        <td className="py-2.5 pr-3 tabular-nums text-ink-secondary dark:text-slate-300">
                          {cand.skills_demonstrated_count} evidenced
                        </td>
                        <td className="py-2.5 pr-3 font-mono">
                          {(cand.overall_confidence * 100).toFixed(0)}%
                        </td>
                        <td className="py-2.5 pr-3">
                          <Badge tone={cand.needs_human_review ? 'warning' : 'success'}>
                            {cand.needs_human_review ? 'Needs review' : 'Ready'}
                          </Badge>
                        </td>
                        <td className="py-2.5 text-right">
                          <button
                            type="button"
                            onClick={() => onOpenCandidate(cand.candidate_id)}
                            className="font-medium text-accent-600 hover:underline dark:text-accent-300"
                          >
                            Open drawer
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}

        {totalPages > 1 && (
          <div className="mt-4 flex items-center justify-between border-t border-line pt-3 text-xs text-ink-secondary dark:border-line-dark dark:text-slate-400">
            <span>
              Page {safePage} of {totalPages}
            </span>
            <div className="flex gap-2">
              <button
                type="button"
                disabled={safePage <= 1}
                onClick={() => setPage((p) => Math.max(1, p - 1))}
                className="rounded-full border border-line px-3 py-1 font-medium text-ink disabled:opacity-40 dark:border-line-dark dark:text-slate-200"
              >
                Previous
              </button>
              <button
                type="button"
                disabled={safePage >= totalPages}
                onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                className="rounded-full border border-line px-3 py-1 font-medium text-ink disabled:opacity-40 dark:border-line-dark dark:text-slate-200"
              >
                Next
              </button>
            </div>
          </div>
        )}
      </Card>
    </section>
  );
}

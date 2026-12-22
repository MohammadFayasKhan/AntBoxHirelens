/*
 * InboxSection.tsx
 * Shows incoming student and placement-cell messages with a privacy routing split bar.
 * Sensitive topics (stipend, offer, complaint, medical, other students) are visibly
 * marked `Human handoff` with `Blocked (no auto-draft)` so recruiters verify zero leakage.
 */
import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Check, Copy, Edit3, ShieldAlert } from 'lucide-react';
import { api } from '../../api/client';
import type { InboxMessageItem } from '../../api/types';
import { Badge, Card, EmptyState, ErrorState, GlassSelect, TableSkeleton } from '../ui';
import { useToast } from '../Toast';
import { describeHandoffReason, formatInboxCategory } from '../../utils/labels';

const PAGE_SIZE = 10;

export function InboxSection() {
  const qc = useQueryClient();
  const { pushToast } = useToast();

  const [handoffFilter, setHandoffFilter] = useState<'all' | 'true' | 'false'>('all');
  const [channelFilter, setChannelFilter] = useState('');
  const [page, setPage] = useState(1);
  const [activeMsg, setActiveMsg] = useState<InboxMessageItem | null>(null);
  const [draftText, setDraftText] = useState('');
  const [safetyErrors, setSafetyErrors] = useState<string[]>([]);

  const inboxQuery = useQuery({
    queryKey: ['inbox-messages', handoffFilter, channelFilter],
    queryFn: () =>
      api.listInboxMessages({
        handoff_only: handoffFilter === 'all' ? undefined : handoffFilter,
        channel: channelFilter || undefined,
      }),
  });

  const saveDraftMutation = useMutation({
    mutationFn: ({ messageId, text }: { messageId: string; text: string }) =>
      api.saveInboxDraft(messageId, text),
    onSuccess: async (resp) => {
      if (!resp.safety_checks_passed) {
        setSafetyErrors(resp.blocked_reasons);
        pushToast('Draft blocked by reply safety policy.', 'error');
        return;
      }
      setSafetyErrors([]);
      pushToast('Safe draft saved locally (never auto-sent).', 'success');
      await qc.invalidateQueries({ queryKey: ['inbox-messages'] });
    },
    onError: (err) => {
      pushToast(err instanceof Error ? err.message : 'Unable to save draft.', 'error');
    },
  });

  const markReviewedMutation = useMutation({
    mutationFn: (messageId: string) => api.markInboxDraftReviewed(messageId),
    onSuccess: async () => {
      pushToast('Draft marked reviewed (still never sent automatically).', 'success');
      await qc.invalidateQueries({ queryKey: ['inbox-messages'] });
    },
    onError: (err) => {
      pushToast(err instanceof Error ? err.message : 'Unable to mark reviewed.', 'error');
    },
  });

  const items = inboxQuery.data?.items ?? [];
  const totalPages = Math.max(1, Math.ceil(items.length / PAGE_SIZE));
  const safePage = Math.min(page, totalPages);
  const visible = items.slice((safePage - 1) * PAGE_SIZE, safePage * PAGE_SIZE);

  const openDraftEditor = (msg: InboxMessageItem) => {
    setActiveMsg(msg);
    setDraftText(msg.reply_draft || '');
    setSafetyErrors([]);
  };

  const copyDraft = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      pushToast('Draft copied to clipboard for manual sending.', 'info');
    } catch {
      pushToast('Clipboard unavailable in this browser.', 'warning');
    }
  };

  return (
    <section
      id="section-inbox"
      aria-labelledby="section-inbox-title"
      className="scroll-mt-20"
    >
      <Card
        title="Inbox Operations"
        subtitle="Stipend/offer negotiations, complaints, other-student queries and personal/medical messages always route to a human and never reach external LLMs. Messages are never auto-sent."
        action={
          <div className="flex flex-wrap items-center gap-2">
            <GlassSelect
              ariaLabel="Filter inbox by routing"
              value={handoffFilter}
              align="right"
              onChange={(val) => {
                setHandoffFilter(val as 'all' | 'true' | 'false');
                setPage(1);
              }}
              options={[
                { value: 'all', label: `All messages (${items.length})` },
                { value: 'true', label: 'Mandatory human handoff' },
                { value: 'false', label: 'Safe drafts available' },
              ]}
            />
            <GlassSelect
              ariaLabel="Filter inbox by channel"
              value={channelFilter}
              align="right"
              onChange={(val) => {
                setChannelFilter(val);
                setPage(1);
              }}
              options={[
                { value: '', label: 'All channels' },
                { value: 'email', label: 'Email' },
                { value: 'whatsapp', label: 'WhatsApp' },
              ]}
            />
          </div>
        }
      >
        {inboxQuery.isLoading ? (
          <TableSkeleton rows={5} />
        ) : inboxQuery.isError ? (
          <ErrorState message="Unable to load inbox messages." />
        ) : items.length === 0 ? (
          <EmptyState title="No messages match" description="Adjust filters to inspect other messages." />
        ) : (
          <div className="space-y-4">
            {/*
              * Routing Safety Split Bar:
              * Clearly visualizes how many incoming messages stay strictly human-only
              * versus routine requests eligible for a safe, non-binding draft.
              */}
            {(() => {
              const handoffs = items.filter((m) => m.handoff_required).length;
              const drafts = items.length - handoffs;
              const total = Math.max(1, items.length);
              const handoffPct = Math.round((handoffs / total) * 100);
              const draftPct = 100 - handoffPct;
              return (
                <div className="rounded-xl border border-line bg-surface-muted/60 p-3 dark:border-line-dark dark:bg-surface-dark-muted/60">
                  <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
                    <span className="font-semibold text-ink dark:text-white">
                      Privacy & Routing Split ({items.length} shown)
                    </span>
                    <div className="flex flex-wrap items-center gap-2">
                      <button
                        type="button"
                        onClick={() => {
                          setHandoffFilter((v) => (v === 'true' ? 'all' : 'true'));
                          setPage(1);
                        }}
                        className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-medium transition-all ${
                          handoffFilter === 'true'
                            ? 'border-rose-400 bg-danger-soft text-danger'
                            : 'border-line bg-white text-ink-secondary hover:text-ink dark:border-line-dark dark:bg-surface-dark dark:text-slate-300'
                        }`}
                      >
                        <span className="h-1.5 w-1.5 rounded-full bg-rose-500" />
                        Human only {handoffs} ({handoffPct}%)
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setHandoffFilter((v) => (v === 'false' ? 'all' : 'false'));
                          setPage(1);
                        }}
                        className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-medium transition-all ${
                          handoffFilter === 'false'
                            ? 'border-emerald-400 bg-success-soft text-success'
                            : 'border-line bg-white text-ink-secondary hover:text-ink dark:border-line-dark dark:bg-surface-dark dark:text-slate-300'
                        }`}
                      >
                        <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
                        Safe draft {drafts} ({draftPct}%)
                      </button>
                    </div>
                  </div>
                  <div className="mt-2 flex h-2 w-full overflow-hidden rounded-full bg-line/70 dark:bg-surface-dark">
                    <div
                      className="h-full bg-rose-500 transition-all duration-500"
                      style={{ width: `${handoffPct}%` }}
                    />
                    <div
                      className="h-full bg-emerald-500 transition-all duration-500"
                      style={{ width: `${draftPct}%` }}
                    />
                  </div>
                </div>
              );
            })()}
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead>
                  <tr className="border-b border-line text-ink-secondary dark:border-line-dark dark:text-slate-400">
                    <th className="py-2 pr-3 font-medium">Message ID</th>
                    <th className="py-2 pr-3 font-medium">Channel</th>
                    <th className="py-2 pr-3 font-medium">Category</th>
                    <th className="py-2 pr-3 font-medium">Confidence</th>
                    <th className="py-2 pr-3 font-medium">Handoff</th>
                    <th className="py-2 pr-3 font-medium">Draft Status</th>
                    <th className="py-2 pr-3 font-medium">Explanation</th>
                    <th className="py-2 text-right font-medium">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-line dark:divide-line-dark">
                  {visible.map((m) => (
                    <tr
                      key={m.message_id}
                      className="hover:bg-surface-muted/60 dark:hover:bg-surface-dark-muted/60"
                    >
                      <td className="py-2.5 pr-3 font-mono font-semibold text-ink dark:text-white">
                        {m.message_id}
                      </td>
                      <td className="py-2.5 pr-3 capitalize text-ink-secondary dark:text-slate-300">
                        {m.channel}
                      </td>
                      <td className="py-2.5 pr-3 font-medium text-ink dark:text-slate-200">
                        {formatInboxCategory(m.category)}
                      </td>
                      <td className="py-2.5 pr-3 font-mono">
                        {(m.confidence * 100).toFixed(0)}%
                      </td>
                      <td className="py-2.5 pr-3">
                        {m.handoff_required ? (
                          <Badge tone="danger">Human handoff</Badge>
                        ) : (
                          <Badge tone="success">Routine</Badge>
                        )}
                      </td>
                      <td className="py-2.5 pr-3">
                        {m.handoff_required ? (
                          <span className="text-ink-secondary">Blocked (no auto-draft)</span>
                        ) : m.draft_reviewed ? (
                          <Badge tone="success">Reviewed</Badge>
                        ) : (
                          <Badge tone="info">Draft ready</Badge>
                        )}
                      </td>
                      <td className="max-w-xs py-2.5 pr-3 text-ink-secondary dark:text-slate-300">
                        {m.handoff_required
                          ? describeHandoffReason(m.category, m.handoff_reason)
                          : 'Safe routine draft verified against no-promise policy.'}
                      </td>
                      <td className="py-2.5 text-right">
                        {m.handoff_required ? (
                          <span className="inline-flex items-center gap-1 text-[11px] font-medium text-warning">
                            <ShieldAlert className="h-3.5 w-3.5" />
                            Human only
                          </span>
                        ) : (
                          <div className="inline-flex items-center gap-1.5">
                            <button
                              type="button"
                              onClick={() => openDraftEditor(m)}
                              className="inline-flex items-center gap-1 rounded-full border border-line px-2.5 py-1 text-[11px] font-medium text-ink hover:bg-surface-muted dark:border-line-dark dark:text-slate-200"
                            >
                              <Edit3 className="h-3 w-3" />
                              View / Edit
                            </button>
                            {m.reply_draft && (
                              <button
                                type="button"
                                onClick={() => copyDraft(m.reply_draft!)}
                                aria-label={`Copy draft for ${m.message_id}`}
                                className="rounded-full border border-line p-1 text-ink-secondary hover:text-ink dark:border-line-dark"
                                title="Copy draft"
                              >
                                <Copy className="h-3 w-3" />
                              </button>
                            )}
                            {!m.draft_reviewed && (
                              <button
                                type="button"
                                onClick={() => markReviewedMutation.mutate(m.message_id)}
                                className="inline-flex items-center gap-1 rounded-full bg-success-soft px-2.5 py-1 text-[11px] font-medium text-success hover:opacity-90"
                              >
                                <Check className="h-3 w-3" />
                                Mark reviewed
                              </button>
                            )}
                          </div>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            {activeMsg && !activeMsg.handoff_required && (
              <div className="animate-panel-open rounded-2xl border border-line bg-surface-muted p-4 text-xs dark:border-line-dark dark:bg-surface-dark-muted">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <p className="font-semibold text-ink dark:text-white">
                      Safe Reply Draft - {activeMsg.message_id} ({formatInboxCategory(activeMsg.category)})
                    </p>
                    <p className="text-[11px] text-ink-secondary dark:text-slate-400">
                      Replies never promise a job, deployment or unconfirmed date, and are never sent
                      automatically.
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => setActiveMsg(null)}
                    className="text-xs font-medium text-ink-secondary hover:text-ink"
                  >
                    Close
                  </button>
                </div>

                {safetyErrors.length > 0 && (
                  <div className="mt-2 rounded-xl border border-danger/30 bg-danger-soft p-2.5 text-danger">
                    <p className="font-semibold">Blocked by safety policy:</p>
                    <ul className="mt-1 list-disc pl-4">
                      {safetyErrors.map((err, i) => (
                        <li key={i}>{err}</li>
                      ))}
                    </ul>
                  </div>
                )}

                <textarea
                  rows={4}
                  value={draftText}
                  onChange={(e) => setDraftText(e.target.value)}
                  className="mt-3 w-full rounded-xl border border-line bg-white p-3 text-xs text-ink dark:border-line-dark dark:bg-surface-dark dark:text-slate-100"
                />

                <div className="mt-2.5 flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    disabled={saveDraftMutation.isPending || !draftText.trim()}
                    onClick={() =>
                      saveDraftMutation.mutate({ messageId: activeMsg.message_id, text: draftText })
                    }
                    className="btn-press rounded-full bg-accent-500 px-4 py-1.5 text-xs font-semibold text-white hover:bg-accent-600 disabled:opacity-50"
                  >
                    {saveDraftMutation.isPending ? 'Checking & saving...' : 'Save draft'}
                  </button>
                  <button
                    type="button"
                    onClick={() => copyDraft(draftText)}
                    className="btn-press rounded-full border border-line bg-white px-4 py-1.5 text-xs font-medium text-ink dark:border-line-dark dark:bg-surface-dark dark:text-slate-200"
                  >
                    Copy draft
                  </button>
                  <button
                    type="button"
                    disabled={markReviewedMutation.isPending}
                    onClick={() => markReviewedMutation.mutate(activeMsg.message_id)}
                    className="btn-press rounded-full border border-success/30 bg-success-soft px-4 py-1.5 text-xs font-medium text-success"
                  >
                    Mark reviewed
                  </button>
                </div>
              </div>
            )}

            {totalPages > 1 && (
              <div className="flex items-center justify-between border-t border-line pt-3 text-xs text-ink-secondary dark:border-line-dark dark:text-slate-400">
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
          </div>
        )}
      </Card>
    </section>
  );
}

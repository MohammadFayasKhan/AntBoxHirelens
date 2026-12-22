/*
 * SystemAdminSection.tsx
 * Expandable system diagnostics and AI provider routing panel accessible directly in
 * standalone dashboard mode. Displays live provider readiness, active fallback model,
 * and allows switching routing mode safely without exposing any secret keys.
 */
import { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ChevronDown, ChevronRight, Server, Shield } from 'lucide-react';
import { api } from '../../api/client';
import type { AuthUser, ProviderStatusResponse } from '../../api/types';
import { Badge, Card, GlassSelect } from '../ui';
import { useToast } from '../Toast';
import { describeProviderState } from '../../utils/labels';

export function SystemAdminSection({
  providerHealth,
  user,
}: {
  providerHealth: ProviderStatusResponse;
  user?: AuthUser;
}) {
  const qc = useQueryClient();
  const { pushToast } = useToast();
  const [expanded, setExpanded] = useState(false);

  const isAdmin = true; // Standalone dashboard: all operational diagnostics & routing are open.
  void user;

  const telemetryQuery = useQuery({
    queryKey: ['ai-telemetry'],
    queryFn: () => api.aiTelemetry(),
    enabled: expanded,
  });

  const sysQuery = useQuery({
    queryKey: ['system-status'],
    queryFn: () => api.systemStatus(),
    enabled: expanded && isAdmin,
    retry: false,
  });

  const tracesQuery = useQuery({
    queryKey: ['traces'],
    queryFn: () => api.listTraces(20),
    enabled: expanded && isAdmin,
    retry: false,
  });

  const gemini = providerHealth.providers.find((p) => p.provider === 'gemini');
  const groq = providerHealth.providers.find((p) => p.provider === 'groq');
  const mock = providerHealth.providers.find((p) => p.provider === 'mock');

  const [mode, setMode] = useState(providerHealth.mode);
  const [primary, setPrimary] = useState(providerHealth.primary_provider);
  const [secondary, setSecondary] = useState(providerHealth.secondary_provider);
  const [offlineFallback, setOfflineFallback] = useState(providerHealth.offline_fallback);

  useEffect(() => {
    setMode(providerHealth.mode);
    setPrimary(providerHealth.primary_provider);
    setSecondary(providerHealth.secondary_provider);
    setOfflineFallback(providerHealth.offline_fallback);
  }, [providerHealth]);

  const saveSettingsMutation = useMutation({
    mutationFn: () =>
      api.updateAiSettings({
        llm_provider_mode: mode,
        llm_primary_provider: primary,
        llm_secondary_provider: secondary,
        llm_offline_fallback: offlineFallback,
        gemini_model: gemini?.model_name || 'gemini-2.5-flash',
        groq_model: groq?.model_name || 'openai/gpt-oss-120b',
        llm_max_retries: providerHealth.max_retries,
      }),
    onSuccess: async () => {
      pushToast('Provider routing saved (API keys remain server-side only).', 'success');
      await qc.invalidateQueries({ queryKey: ['dashboard-summary'] });
      await qc.invalidateQueries({ queryKey: ['ai-telemetry'] });
      await qc.invalidateQueries({ queryKey: ['system-status'] });
    },
    onError: (err) => {
      pushToast(err instanceof Error ? err.message : 'Unable to update routing.', 'error');
    },
  });

  const activeProvider =
    mode === 'mock'
      ? mock
      : mode === 'groq'
        ? groq
        : mode === 'gemini'
          ? gemini
          : primary === 'groq'
            ? groq
            : gemini;

  return (
    <section aria-labelledby="section-system-admin">
      <Card>
        <button
          type="button"
          id="section-system-admin"
          aria-expanded={expanded}
          onClick={() => setExpanded((v) => !v)}
          className="flex w-full items-center justify-between gap-3 text-left"
        >
          <div className="flex items-center gap-2.5">
            <Server className="h-4 w-4 text-ink-secondary" />
            <div>
              <h2 className="text-[15px] font-semibold tracking-tight text-ink dark:text-white">
                System & Administration
              </h2>
              <p className="text-xs text-ink-secondary dark:text-slate-400">
                AI provider health, routing, token usage, authentication, audit trail and technical trace
                inspector
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <Badge tone="neutral">Mode: {providerHealth.mode}</Badge>
            {expanded ? (
              <ChevronDown className="h-4 w-4 text-ink-secondary" />
            ) : (
              <ChevronRight className="h-4 w-4 text-ink-secondary" />
            )}
          </div>
        </button>

        {expanded && (
          <div className="animate-panel-open mt-5 space-y-5 border-t border-line pt-5 dark:border-line-dark">
            {/* Provider Status & Telemetry Summary */}
            <div className="grid gap-4 md:grid-cols-3">
              <div className="rounded-2xl border border-line bg-surface-muted p-4 text-xs dark:border-line-dark dark:bg-surface-dark-muted">
                <p className="font-semibold text-ink dark:text-white">AI Providers</p>
                <dl className="mt-2.5 space-y-2">
                  {[
                    { label: 'Gemini', item: gemini },
                    { label: 'Groq', item: groq },
                    { label: 'Mock fallback', item: mock },
                  ].map(({ label, item }) => {
                    const st = describeProviderState(item?.verification_status, item?.status);
                    return (
                      <div key={label} className="flex items-center justify-between gap-2">
                        <dt className="text-ink-secondary dark:text-slate-400">{label}</dt>
                        <dd>
                          <Badge tone={st.tone}>{st.label}</Badge>
                        </dd>
                      </div>
                    );
                  })}
                </dl>
                <p className="mt-3 text-[11px] text-ink-secondary dark:text-slate-400">
                  Active model:{' '}
                  <span className="font-mono text-ink dark:text-white">
                    {activeProvider?.model_name || 'deterministic-offline-v1'}
                  </span>
                </p>
                <p className="mt-0.5 text-[11px] text-ink-secondary dark:text-slate-400">
                  Routing: {providerHealth.primary_provider} → {providerHealth.secondary_provider}
                  {providerHealth.offline_fallback ? ' → mock' : ''}
                </p>
              </div>

              <div className="rounded-2xl border border-line bg-surface-muted p-4 text-xs dark:border-line-dark dark:bg-surface-dark-muted">
                <p className="font-semibold text-ink dark:text-white">Usage & Cost</p>
                <dl className="mt-2.5 space-y-2">
                  <div className="flex justify-between">
                    <dt className="text-ink-secondary dark:text-slate-400">Actual tokens</dt>
                    <dd className="font-mono font-semibold text-ink dark:text-white">
                      {telemetryQuery.data ? telemetryQuery.data.total_tokens.toLocaleString() : '-'}
                    </dd>
                  </div>
                  <div className="flex justify-between">
                    <dt className="text-ink-secondary dark:text-slate-400">Estimated cost</dt>
                    <dd className="font-mono font-semibold text-ink dark:text-white">
                      {telemetryQuery.data
                        ? `$${telemetryQuery.data.estimated_cost_usd.toFixed(5)}`
                        : '-'}
                    </dd>
                  </div>
                  <div className="flex justify-between">
                    <dt className="text-ink-secondary dark:text-slate-400">LLM calls / Fallbacks</dt>
                    <dd className="font-mono text-ink dark:text-white">
                      {telemetryQuery.data
                        ? `${telemetryQuery.data.total_events} / ${telemetryQuery.data.fallback_events}`
                        : '-'}
                    </dd>
                  </div>
                </dl>
                <p className="mt-3 text-[11px] text-ink-secondary dark:text-slate-400">
                  Credentials stay in server environment variables and are never exposed to the browser.
                </p>
              </div>

              <div className="rounded-2xl border border-line bg-surface-muted p-4 text-xs dark:border-line-dark dark:bg-surface-dark-muted">
                <p className="font-semibold text-ink dark:text-white">Session & Database</p>
                <dl className="mt-2.5 space-y-2">
                  <div className="flex justify-between">
                    <dt className="text-ink-secondary dark:text-slate-400">Database</dt>
                    <dd>
                      <Badge tone="success">
                        {sysQuery.data
                          ? `DuckDB (${sysQuery.data.database_tables_count} tables)`
                          : 'DuckDB Ready'}
                      </Badge>
                    </dd>
                  </div>
                  <div className="flex justify-between">
                    <dt className="text-ink-secondary dark:text-slate-400">User role</dt>
                    <dd className="font-medium capitalize text-ink dark:text-white">
                      {user?.role || 'Unauthenticated'}
                    </dd>
                  </div>
                  <div className="flex justify-between">
                    <dt className="text-ink-secondary dark:text-slate-400">Authentication</dt>
                    <dd className="font-medium text-ink dark:text-white">
                      {user ? `Signed in (${user.email})` : 'Not signed in'}
                    </dd>
                  </div>
                </dl>
              </div>
            </div>

            {/* Standalone Provider Routing, Audit Trail & Technical Trace Inspector */}
            {!isAdmin ? null : (
              <div className="space-y-4">
                <div className="rounded-2xl border border-line bg-white p-4 text-xs dark:border-line-dark dark:bg-surface-dark">
                  <div className="flex items-center gap-1.5 font-semibold text-ink dark:text-white">
                    <Shield className="h-3.5 w-3.5 text-accent-500" />
                    Administrator Provider Routing
                  </div>
                  <div className="mt-3 grid gap-3 sm:grid-cols-4">
                    <div className="space-y-1">
                      <span className="block text-ink-secondary">Provider mode</span>
                      <GlassSelect
                        ariaLabel="LLM provider mode"
                        value={mode}
                        fullWidth
                        onChange={(val) => setMode(val as ProviderStatusResponse['mode'])}
                        options={[
                          { value: 'mock', label: 'mock (offline)', description: 'Zero keys, deterministic' },
                          { value: 'auto', label: 'auto (failover)', description: 'Primary → secondary → mock' },
                          { value: 'gemini', label: 'gemini', description: 'Google Gemini API' },
                          { value: 'groq', label: 'groq', description: 'Groq Cloud API' },
                        ]}
                      />
                    </div>
                    <div className="space-y-1">
                      <span className="block text-ink-secondary">Primary</span>
                      <GlassSelect
                        ariaLabel="Primary LLM provider"
                        value={primary}
                        fullWidth
                        onChange={(val) => setPrimary(val as 'gemini' | 'groq')}
                        options={[
                          { value: 'gemini', label: 'gemini' },
                          { value: 'groq', label: 'groq' },
                        ]}
                      />
                    </div>
                    <div className="space-y-1">
                      <span className="block text-ink-secondary">Secondary</span>
                      <GlassSelect
                        ariaLabel="Secondary LLM provider"
                        value={secondary}
                        fullWidth
                        onChange={(val) => setSecondary(val as 'gemini' | 'groq' | 'none')}
                        options={[
                          { value: 'groq', label: 'groq' },
                          { value: 'gemini', label: 'gemini' },
                          { value: 'none', label: 'none' },
                        ]}
                      />
                    </div>
                    <label className="flex items-center gap-2 pt-4">
                      <input
                        type="checkbox"
                        checked={offlineFallback}
                        onChange={(e) => setOfflineFallback(e.target.checked)}
                        className="rounded border-line accent-accent-500"
                      />
                      <span>Offline mock fallback</span>
                    </label>
                  </div>
                  <div className="mt-3">
                    <button
                      type="button"
                      disabled={saveSettingsMutation.isPending}
                      onClick={() => saveSettingsMutation.mutate()}
                      className="btn-press rounded-full bg-accent-500 px-4 py-1.5 text-xs font-semibold text-white hover:bg-accent-600 disabled:opacity-50"
                    >
                      {saveSettingsMutation.isPending ? 'Saving...' : 'Save routing'}
                    </button>
                  </div>
                </div>

                {/* Recent Audit Events */}
                {sysQuery.data && (
                  <div className="rounded-2xl border border-line bg-white p-4 text-xs dark:border-line-dark dark:bg-surface-dark">
                    <p className="font-semibold text-ink dark:text-white">
                      Recent Audit Events ({sysQuery.data.audit_logs.length})
                    </p>
                    <div className="mt-2.5 max-h-52 overflow-y-auto">
                      <table className="w-full text-left text-[11px]">
                        <thead>
                          <tr className="border-b border-line text-ink-secondary dark:border-line-dark">
                            <th className="py-1.5 pr-2 font-medium">Action</th>
                            <th className="py-1.5 pr-2 font-medium">Actor</th>
                            <th className="py-1.5 pr-2 font-medium">Resource</th>
                            <th className="py-1.5 pr-2 font-medium">Outcome</th>
                            <th className="py-1.5 font-medium">Time</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-line dark:divide-line-dark">
                          {sysQuery.data.audit_logs.slice(0, 15).map((ev) => (
                            <tr key={ev.audit_id}>
                              <td className="py-1.5 pr-2 font-mono">{ev.action}</td>
                              <td className="py-1.5 pr-2">{ev.actor_email}</td>
                              <td className="py-1.5 pr-2 font-mono">
                                {ev.resource_type}
                                {ev.resource_id ? `:${ev.resource_id}` : ''}
                              </td>
                              <td className="py-1.5 pr-2">{ev.outcome}</td>
                              <td className="py-1.5 text-ink-secondary">
                                {ev.timestamp ? new Date(ev.timestamp).toLocaleTimeString() : '-'}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                )}

                {/* Technical Trace Inspector */}
                {tracesQuery.data && (
                  <div className="rounded-2xl border border-line bg-white p-4 text-xs dark:border-line-dark dark:bg-surface-dark">
                    <p className="font-semibold text-ink dark:text-white">
                      Technical Trace Inspector (Shortlist & Inbox Runs)
                    </p>
                    <div className="mt-2.5 grid gap-3 md:grid-cols-2">
                      <div>
                        <p className="text-[11px] font-medium text-ink-secondary">
                          Shortlist traces ({tracesQuery.data.shortlist_traces.length})
                        </p>
                        <div className="mt-1.5 max-h-40 space-y-1 overflow-y-auto">
                          {tracesQuery.data.shortlist_traces.slice(0, 8).map((t) => (
                            <div
                              key={t.trace_id}
                              className="flex justify-between rounded-lg bg-surface-muted px-2.5 py-1.5 font-mono text-[10px] dark:bg-surface-dark-muted"
                            >
                              <span>
                                {t.requirement_id} · {t.provider_name}
                              </span>
                              <span>
                                {t.total_tokens} tok · {t.latency_ms.toFixed(1)}ms
                              </span>
                            </div>
                          ))}
                        </div>
                      </div>
                      <div>
                        <p className="text-[11px] font-medium text-ink-secondary">
                          Inbox traces ({tracesQuery.data.inbox_traces.length})
                        </p>
                        <div className="mt-1.5 max-h-40 space-y-1 overflow-y-auto">
                          {tracesQuery.data.inbox_traces.slice(0, 8).map((t) => (
                            <div
                              key={t.trace_id}
                              className="flex justify-between rounded-lg bg-surface-muted px-2.5 py-1.5 font-mono text-[10px] dark:bg-surface-dark-muted"
                            >
                              <span>
                                {t.message_id} · {t.llm_skipped_for_privacy ? 'privacy-local' : t.provider_name}
                              </span>
                              <span>
                                {t.total_tokens} tok · {t.latency_ms.toFixed(1)}ms
                              </span>
                            </div>
                          ))}
                        </div>
                      </div>
                    </div>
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

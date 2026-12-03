import { useEffect, useRef, useState } from 'react';
import { Activity, RefreshCw, Server, Zap, HardDrive, AlertCircle } from 'lucide-react';
import { Button } from '../../components/Button';
import { JsonViewer } from '../../components/JsonViewer';
import { api } from '../../protocol/api';
import type { SystemStatus } from '../../protocol/types';
import { BackendsTable } from './BackendsTable';

export function SystemView() {
  const [status, setStatus] = useState<SystemStatus | null>(null);
  const [diagnostics, setDiagnostics] = useState<Record<string, unknown> | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [lastUpdated, setLastUpdated] = useState<number | null>(null);
  const [secondsAgo, setSecondsAgo] = useState<number>(0);

  const isMountedRef = useRef(true);
  const lastUpdatedRef = useRef<number | null>(null);
  const fetchSeqRef = useRef(0);

  const fetchData = async (isManual = false) => {
    if (isManual) setRefreshing(true);
    const seq = ++fetchSeqRef.current;
    try {
      const [sysStatus, diag] = await Promise.all([
        api.status(),
        api.diagnostics().catch(() => ({})),
      ]);
      if (isMountedRef.current && seq === fetchSeqRef.current) {
        const now = Date.now();
        lastUpdatedRef.current = now;
        setStatus(sysStatus);
        setDiagnostics(diag);
        setLastUpdated(now);
        setSecondsAgo(0);
        setError(null);
        setLoading(false);
        setRefreshing(false);
      }
    } catch (err: unknown) {
      if (isMountedRef.current && seq === fetchSeqRef.current) {
        setError(err instanceof Error ? err.message : 'Failed to fetch system telemetry');
        setLoading(false);
        setRefreshing(false);
      }
    }
  };

  // Poll every 10 s while visible (AC 4); empty deps avoids resetting timer on lastUpdated changes.
  useEffect(() => {
    isMountedRef.current = true;
    void fetchData();

    const interval = setInterval(() => {
      if (typeof document !== 'undefined' && !document.hidden) {
        void fetchData();
      }
    }, 10000);

    const secondsTicker = setInterval(() => {
      if (lastUpdatedRef.current !== null) {
        setSecondsAgo(Math.floor((Date.now() - lastUpdatedRef.current) / 1000));
      }
    }, 1000);

    const handleVisibilityChange = () => {
      if (!document.hidden) {
        void fetchData();
      }
    };
    document.addEventListener('visibilitychange', handleVisibilityChange);

    return () => {
      isMountedRef.current = false;
      clearInterval(interval);
      clearInterval(secondsTicker);
      document.removeEventListener('visibilitychange', handleVisibilityChange);
    };
  }, []);

  const cpuPct = status?.system?.cpu_percent ?? null;
  const ramPct = status?.system?.ram_percent ?? null;
  const cache = status?.providers?.cache;

  return (
    <div className="flex h-full min-h-0 flex-col bg-canvas p-4 md:p-6 overflow-auto">
      {/* Header */}
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3 border-b border-line pb-3">
        <div>
          <h1 className="flex items-center gap-2 text-xl font-bold text-ink">
            <Activity className="h-5 w-5 text-accent" />
            System Status & Telemetry
          </h1>
          <p className="text-xs text-ink-dim">
            Live infrastructure diagnostics, provider latency, cache ratios, and hardware resources.
          </p>
        </div>

        <div className="flex items-center gap-3 text-xs">
          {lastUpdated && (
            <span className={`text-[11px] ${secondsAgo > 30 ? 'text-warn' : 'text-ink-dim'}`}>
              Updated {secondsAgo}s ago
            </span>
          )}
          <Button
            variant="secondary"
            size="sm"
            onClick={() => void fetchData(true)}
            loading={refreshing}
            leftIcon={<RefreshCw className="h-3.5 w-3.5" />}
          >
            Refresh
          </Button>
        </div>
      </div>

      {loading && (
        <div className="flex items-center gap-2 py-12 text-xs text-ink-dim">
          <div className="h-4 w-4 animate-spin rounded-full border-2 border-line border-t-accent" />
          Loading status...
        </div>
      )}

      {error && !loading && (
        <div
          role="alert"
          className="mb-4 flex items-center justify-between rounded-lg border border-danger/30 bg-danger/10 p-3 text-xs text-danger"
        >
          <div className="flex items-center gap-2">
            <AlertCircle className="h-4 w-4" />
            <span>{error}</span>
          </div>
          <Button variant="ghost" size="sm" onClick={() => void fetchData(true)}>
            Retry
          </Button>
        </div>
      )}

      {!loading && status && (
        <div className="space-y-6">
          {/* Hardware & Cache Cards */}
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
            {/* CPU */}
            <div className="rounded-lg border border-line bg-panel p-3 shadow-sm">
              <div className="flex items-center justify-between text-xs text-ink-dim mb-1">
                <span className="flex items-center gap-1.5 font-medium">
                  <Server className="h-3.5 w-3.5 text-accent" /> CPU Usage
                </span>
                <span className="font-mono text-ink">{cpuPct !== null ? `${cpuPct}%` : 'N/A'}</span>
              </div>
              <div className="h-2 w-full rounded-full bg-raised overflow-hidden">
                <div
                  className="h-full bg-accent transition-all duration-500"
                  style={{ width: `${Math.min(100, cpuPct ?? 0)}%` }}
                />
              </div>
            </div>

            {/* RAM */}
            <div className="rounded-lg border border-line bg-panel p-3 shadow-sm">
              <div className="flex items-center justify-between text-xs text-ink-dim mb-1">
                <span className="flex items-center gap-1.5 font-medium">
                  <HardDrive className="h-3.5 w-3.5 text-accent" /> Memory
                </span>
                <span className="font-mono text-ink">{ramPct !== null ? `${ramPct}%` : 'N/A'}</span>
              </div>
              <div className="h-2 w-full rounded-full bg-raised overflow-hidden">
                <div
                  className="h-full bg-accent transition-all duration-500"
                  style={{ width: `${Math.min(100, ramPct ?? 0)}%` }}
                />
              </div>
            </div>

            {/* Cache Hits */}
            <div className="rounded-lg border border-line bg-panel p-3 shadow-sm">
              <div className="flex items-center justify-between text-xs text-ink-dim mb-1">
                <span className="flex items-center gap-1.5 font-medium">
                  <Zap className="h-3.5 w-3.5 text-ok" /> Cache Hit Rate
                </span>
                <span className="font-mono text-ink">
                  {cache ? `${(cache.cache_hit_rate * 100).toFixed(1)}%` : 'N/A'}
                </span>
              </div>
              <p className="text-[11px] text-ink-dim">
                {cache ? `${cache.cache_hits} / ${cache.total_requests} requests` : 'No cache telemetry'}
              </p>
            </div>

            {/* Token Savings */}
            <div className="rounded-lg border border-line bg-panel p-3 shadow-sm">
              <div className="flex items-center justify-between text-xs text-ink-dim mb-1">
                <span className="font-medium">Token Savings</span>
                <span className="font-mono text-ok">
                  {cache ? `${cache.estimated_token_savings_pct.toFixed(0)}%` : 'N/A'}
                </span>
              </div>
              <p className="text-[11px] text-ink-dim">
                {cache ? `${cache.total_cached_tokens.toLocaleString()} cached` : '0 tokens'}
              </p>
            </div>
          </div>

          {/* Model Backends */}
          <div>
            <h2 className="text-sm font-semibold text-ink mb-2">Configured Model Backends</h2>
            <BackendsTable backends={status.providers.backends || {}} />
          </div>

          {/* Diagnostics JSON */}
          {diagnostics && Object.keys(diagnostics).length > 0 && (
            <div>
              <h2 className="text-sm font-semibold text-ink mb-2">Diagnostics Payload</h2>
              <div className="rounded-lg border border-line bg-panel p-3">
                <JsonViewer data={diagnostics} initialExpanded={false} />
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

import { AlertTriangle, CheckCircle2, XCircle } from 'lucide-react';
import { Badge } from '../../components/Badge';
import type { Backend } from '../../protocol/types';

interface BackendsTableProps {
  backends: Record<string, Backend>;
}

export function BackendsTable({ backends }: BackendsTableProps) {
  const backendList = Object.values(backends);

  if (backendList.length === 0) {
    return (
      <div className="rounded-lg border border-line bg-panel p-4 text-xs text-ink-dim">
        No active model backends reported by the system.
      </div>
    );
  }

  return (
    <div className="overflow-x-auto rounded-lg border border-line bg-panel">
      <table className="w-full border-collapse text-left text-xs">
        <thead className="border-b border-line bg-raised font-semibold text-ink">
          <tr>
            <th className="px-3 py-2">Backend ID</th>
            <th className="px-3 py-2">Model</th>
            <th className="px-3 py-2">Adapter</th>
            <th className="px-3 py-2">Availability</th>
            <th className="px-3 py-2">Latency</th>
            <th className="px-3 py-2">Circuit Breaker</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-line">
          {backendList.map((b) => (
            <tr key={b.id} className="hover:bg-raised/40">
              <td className="px-3 py-2 font-mono font-medium text-ink">{b.id}</td>
              <td className="px-3 py-2 text-ink">{b.model}</td>
              <td className="px-3 py-2 text-ink-dim">{b.adapter}</td>
              <td className="px-3 py-2">
                <span className="flex items-center gap-1.5">
                  {b.available ? (
                    <CheckCircle2 className="h-3.5 w-3.5 text-ok" />
                  ) : (
                    <XCircle className="h-3.5 w-3.5 text-danger" />
                  )}
                  <span className={b.available ? 'text-ok' : 'text-danger'}>
                    {b.status || (b.available ? 'Ready' : 'Unavailable')}
                  </span>
                  {b.quota_exhausted && (
                    <Badge variant="warn" size="sm">
                      <span className="flex items-center gap-0.5">
                        <AlertTriangle className="h-3 w-3" /> Quota Exhausted
                      </span>
                    </Badge>
                  )}
                </span>
              </td>
              <td className="px-3 py-2">
                {b.latency_ms !== undefined ? (
                  <span className="font-mono text-ink">
                    {b.latency_ms} ms {b.latency_tier && `(${b.latency_tier})`}
                  </span>
                ) : (
                  <span className="text-ink-dim">—</span>
                )}
              </td>
              <td className="px-3 py-2 font-mono text-ink-dim">
                {b.circuit_breaker || 'closed'}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

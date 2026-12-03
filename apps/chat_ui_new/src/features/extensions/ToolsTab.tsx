import { useCallback, useEffect, useState } from 'react';
import { AlertTriangle, Radio, RefreshCw, Search, Wrench } from 'lucide-react';
import { Badge } from '../../components/Badge';
import { Button } from '../../components/Button';
import { ErrorState } from '../../components/ErrorState';
import { Switch } from '../../components/Switch';
import { toast } from '../../components/toast';
import { api } from '../../protocol/api';
import type { ToolInfo } from '../../protocol/types';

export function ToolsTab() {
  const [tools, setTools] = useState<ToolInfo[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [search, setSearch] = useState('');
  const [categoryFilter, setCategoryFilter] = useState('all');
  const [actionPendingName, setActionPendingName] = useState<string | null>(null);

  const fetchTools = useCallback(async () => {
    setLoadError(null);
    try {
      const list = await api.listTools();
      setTools(list);
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : 'Failed to load tools';
      setLoadError(msg);
      toast.error(msg);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void fetchTools();
  }, [fetchTools]);

  const handleToggle = async (t: ToolInfo, enabled: boolean) => {
    const name = t.function?.name || t.type;
    setActionPendingName(name);
    try {
      await api.setToolEnabled(name, enabled);
      if (enabled && t.is_destructive) {
        toast.warn(`Enabled destructive tool "${name}" — approvals still apply when required`);
      } else {
        toast.success(`${name} ${enabled ? 'enabled' : 'disabled'}`);
      }
      await fetchTools();
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : 'Failed to update tool');
    } finally {
      setActionPendingName(null);
    }
  };

  const handleCheck = async (t: ToolInfo) => {
    const name = t.function?.name || t.type;
    setActionPendingName(name);
    try {
      const res = await api.checkTool(name);
      toast.success(`${name} check status: ${res.status || 'OK'}`);
      await fetchTools();
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : 'Tool check failed');
    } finally {
      setActionPendingName(null);
    }
  };

  const categories = Array.from(new Set(tools.map((t) => t.category).filter(Boolean)));

  const filtered = tools.filter((t) => {
    const name = t.function?.name || t.type;
    if (categoryFilter !== 'all' && t.category !== categoryFilter) return false;
    if (search.trim()) {
      const q = search.toLowerCase();
      const matchName = name.toLowerCase().includes(q);
      const matchDesc = (t.function?.description || '').toLowerCase().includes(q);
      const matchCat = (t.category || '').toLowerCase().includes(q);
      if (!matchName && !matchDesc && !matchCat) return false;
    }
    return true;
  });

  if (loading) {
    return <div className="p-6 text-xs text-ink-dim">Loading tools...</div>;
  }

  if (loadError && tools.length === 0) {
    return (
      <ErrorState
        title="Failed to load tools"
        message={loadError}
        onRetry={() => {
          setLoading(true);
          void fetchTools();
        }}
      />
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2 rounded-lg border border-line bg-panel p-2">
        <div className="relative min-w-[200px] flex-1">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-dim" />
          <input
            type="text"
            aria-label="Search tools"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search tools by name or description..."
            className="h-8 w-full rounded border border-line bg-canvas pl-8 pr-2 text-xs text-ink placeholder:text-ink-dim focus:border-accent focus:outline-none"
          />
        </div>

        <select
          aria-label="Filter tools by category"
          value={categoryFilter}
          onChange={(e) => setCategoryFilter(e.target.value)}
          className="h-8 rounded border border-line bg-canvas px-2.5 text-xs text-ink focus:border-accent focus:outline-none"
        >
          <option value="all">All categories</option>
          {categories.map((cat) => (
            <option key={cat} value={cat}>
              {cat}
            </option>
          ))}
        </select>
      </div>

      <div className="overflow-x-auto rounded-lg border border-line bg-panel">
        <table className="w-full border-collapse text-left text-xs">
          <thead className="border-b border-line bg-raised font-semibold text-ink">
            <tr>
              <th className="px-3 py-2">Tool</th>
              <th className="px-3 py-2">Category</th>
              <th className="px-3 py-2">Badges</th>
              <th className="px-3 py-2">Enabled</th>
              <th className="px-3 py-2 text-right">Actions</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {filtered.map((t) => {
              const name = t.function?.name || t.type;
              const isPending = actionPendingName === name;
              return (
                <tr key={name} className="hover:bg-raised/40">
                  <td className="px-3 py-2">
                    <div className="flex items-center gap-2">
                      <Wrench className="h-3.5 w-3.5 text-accent shrink-0" />
                      <div>
                        <div className="font-semibold text-ink font-mono">{name}</div>
                        <div className="text-[11px] text-ink-dim line-clamp-1">
                          {t.function?.description || 'No description provided.'}
                        </div>
                      </div>
                    </div>
                  </td>
                  <td className="px-3 py-2">
                    <span className="rounded bg-raised px-1.5 py-0.5 text-[10px] font-mono text-ink-dim">
                      {t.category || 'general'}
                    </span>
                  </td>
                  <td className="px-3 py-2">
                    <div className="flex items-center gap-1.5">
                      {t.is_destructive && (
                        <span title="Warning: This tool can perform destructive filesystem or system operations">
                          <Badge variant="danger" size="sm">
                            <span className="flex items-center gap-1">
                              <AlertTriangle className="h-3 w-3" /> Destructive
                            </span>
                          </Badge>
                        </span>
                      )}
                      {t.live && (
                        <Badge variant="ok" size="sm">
                          <span className="flex items-center gap-1">
                            <Radio className="h-3 w-3" /> Live
                          </span>
                        </Badge>
                      )}
                    </div>
                  </td>
                  <td className="px-3 py-2">
                    <Switch
                      checked={t.enabled}
                      disabled={isPending}
                      aria-label={`Enable ${name}`}
                      onChange={(checked) => void handleToggle(t, checked)}
                    />
                  </td>
                  <td className="px-3 py-2 text-right">
                    <Button
                      variant="ghost"
                      size="sm"
                      loading={isPending}
                      onClick={() => void handleCheck(t)}
                      leftIcon={<RefreshCw className="h-3 w-3" />}
                    >
                      Check
                    </Button>
                  </td>
                </tr>
              );
            })}
            {filtered.length === 0 && (
              <tr>
                <td colSpan={5} className="p-6 text-center text-ink-dim">
                  No matching tools found.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}

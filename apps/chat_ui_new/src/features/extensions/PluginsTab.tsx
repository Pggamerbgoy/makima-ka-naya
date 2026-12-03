import { useCallback, useEffect, useState } from 'react';
import { Plus, Puzzle, RefreshCw, Trash2 } from 'lucide-react';
import { Badge } from '../../components/Badge';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { ErrorState } from '../../components/ErrorState';
import { Switch } from '../../components/Switch';
import { toast } from '../../components/toast';
import { api } from '../../protocol/api';
import type { PluginCatalogItem, PluginItem } from '../../protocol/types';
import { PluginCatalogSection } from './PluginCatalogSection';
import { PluginWizardDialog } from './PluginWizardDialog';

export function PluginsTab() {
  const [installed, setInstalled] = useState<PluginItem[]>([]);
  const [catalog, setCatalog] = useState<PluginCatalogItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [syncing, setSyncing] = useState(false);
  const [actionPendingId, setActionPendingId] = useState<string | null>(null);
  const [wizardOpen, setWizardOpen] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<PluginItem | null>(null);

  const fetchPluginsData = useCallback(async () => {
    setLoadError(null);
    try {
      const [inst, cat] = await Promise.all([
        api.listPlugins(),
        api.pluginCatalog().catch(() => []),
      ]);
      setInstalled(inst);
      setCatalog(cat);
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : 'Failed to load plugins';
      setLoadError(msg);
      toast.error(msg);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void fetchPluginsData();
  }, [fetchPluginsData]);

  const handleSync = async () => {
    setSyncing(true);
    try {
      await api.syncPlugins();
      toast.success('Plugins synced successfully');
      await fetchPluginsData();
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : 'Plugin sync failed');
    } finally {
      setSyncing(false);
    }
  };

  const handleToggle = async (plugin: PluginItem, enabled: boolean) => {
    setActionPendingId(plugin.id);
    try {
      await api.togglePlugin(plugin.id, enabled);
      toast.success(`${plugin.name} ${enabled ? 'enabled' : 'disabled'}`);
      await fetchPluginsData();
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : 'Failed to update plugin');
    } finally {
      setActionPendingId(null);
    }
  };

  const handleDelete = async () => {
    if (!deleteTarget) return;
    setActionPendingId(deleteTarget.id);
    try {
      await api.deletePlugin(deleteTarget.id);
      toast.success(`${deleteTarget.name} uninstalled`);
      setDeleteTarget(null);
      await fetchPluginsData();
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : 'Uninstall failed');
    } finally {
      setActionPendingId(null);
    }
  };

  const handleInstallCatalogItem = async (item: PluginCatalogItem) => {
    setActionPendingId(item.id);
    try {
      await api.installPlugin({
        id: item.id,
        name: item.name,
        kind: item.kind || 'openapi',
        description: item.description || '',
        spec_url: item.spec_url,
        spec_raw: item.spec_raw,
        base_url: item.base_url,
        command: item.command,
        args: item.args || [],
        auth_type: item.auth_type || 'none',
      });
      toast.success(`${item.name} installed`);
      await fetchPluginsData();
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : 'Failed to install catalog item');
    } finally {
      setActionPendingId(null);
    }
  };

  if (loading) {
    return <div className="p-6 text-xs text-ink-dim">Loading plugins...</div>;
  }

  if (loadError && installed.length === 0) {
    return (
      <ErrorState
        title="Failed to load plugins"
        message={loadError}
        onRetry={() => {
          setLoading(true);
          void fetchPluginsData();
        }}
      />
    );
  }

  const installedIds = new Set(installed.map((p) => p.id));

  return (
    <div className="space-y-6">
      <div>
        <div className="mb-3 flex items-center justify-between">
          <h2 className="text-sm font-semibold text-ink">Installed Plugins ({installed.length})</h2>
          <div className="flex items-center gap-2">
            <Button
              variant="secondary"
              size="sm"
              onClick={() => void handleSync()}
              loading={syncing}
              leftIcon={<RefreshCw className="h-3.5 w-3.5" />}
            >
              Sync
            </Button>
            <Button
              variant="primary"
              size="sm"
              onClick={() => setWizardOpen(true)}
              leftIcon={<Plus className="h-3.5 w-3.5" />}
            >
              Add from URL
            </Button>
          </div>
        </div>

        {installed.length === 0 ? (
          <div className="rounded-lg border border-line bg-panel p-6 text-center text-xs text-ink-dim">
            No plugins installed yet. Explore the catalog below or add one from an OpenAPI URL.
          </div>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
            {installed.map((p) => {
              const isPending = actionPendingId === p.id;
              return (
                <div
                  key={p.id}
                  className="flex flex-col justify-between rounded-lg border border-line bg-panel p-3.5 shadow-sm"
                >
                  <div>
                    <div className="flex items-center justify-between mb-2">
                      <div className="flex items-center gap-2">
                        <Puzzle className="h-4 w-4 text-accent" />
                        <span className="font-semibold text-xs text-ink">{p.name}</span>
                      </div>
                      <Badge variant={p.health === 'ready' ? 'ok' : 'info'} size="sm">
                        {p.health || 'ready'}
                      </Badge>
                    </div>
                    <p className="text-[11px] text-ink-dim line-clamp-2 mb-2">
                      {p.description || 'Extension bundle with integrated agent capabilities.'}
                    </p>
                    <div className="flex items-center justify-between text-[10px] text-ink-faint font-mono">
                      <span>{p.tools_count} tools registered</span>
                      {p.version && <span>v{p.version}</span>}
                    </div>
                    {p.last_error && (
                      <p className="mt-1.5 text-[10px] text-danger line-clamp-1">
                        Last error: {p.last_error}
                      </p>
                    )}
                  </div>

                  <div className="mt-4 flex items-center justify-between border-t border-line/60 pt-2.5">
                    <Switch
                      checked={p.enabled}
                      disabled={isPending}
                      aria-label={`Enable ${p.name}`}
                      onChange={(checked) => void handleToggle(p, checked)}
                    />
                    <Button
                      variant="ghost"
                      size="sm"
                      disabled={isPending}
                      onClick={() => setDeleteTarget(p)}
                      className="text-danger hover:bg-danger/10"
                      leftIcon={<Trash2 className="h-3 w-3" />}
                    >
                      Uninstall
                    </Button>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      <PluginCatalogSection
        catalog={catalog}
        installedIds={installedIds}
        actionPendingId={actionPendingId}
        onInstall={(item) => void handleInstallCatalogItem(item)}
      />

      <PluginWizardDialog
        open={wizardOpen}
        onClose={() => setWizardOpen(false)}
        onInstalled={fetchPluginsData}
      />

      {deleteTarget && (
        <Dialog open={!!deleteTarget} onClose={() => setDeleteTarget(null)} title="Confirm Uninstall">
          <div className="space-y-3 p-1">
            <p className="text-xs text-ink">
              Are you sure you want to uninstall {deleteTarget.name}? Registered tools and agent hooks will be removed.
            </p>
            <div className="flex justify-end gap-2 pt-2 border-t border-line">
              <Button variant="ghost" size="sm" onClick={() => setDeleteTarget(null)}>
                Cancel
              </Button>
              <Button
                variant="danger"
                size="sm"
                loading={actionPendingId === deleteTarget.id}
                onClick={() => void handleDelete()}
                leftIcon={<Trash2 className="h-3.5 w-3.5" />}
              >
                Confirm Uninstall
              </Button>
            </div>
          </div>
        </Dialog>
      )}
    </div>
  );
}

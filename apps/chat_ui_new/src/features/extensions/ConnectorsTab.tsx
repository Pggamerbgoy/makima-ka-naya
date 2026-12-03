import { useCallback, useEffect, useState } from 'react';
import { Key, Plug, Power, RefreshCw, Trash2 } from 'lucide-react';
import { Badge } from '../../components/Badge';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { ErrorState } from '../../components/ErrorState';
import { Switch } from '../../components/Switch';
import { toast } from '../../components/toast';
import { api, type ConnectorConfigurePayload } from '../../protocol/api';
import type { Connector } from '../../protocol/types';
import { ConnectorConfigDialog } from './ConnectorConfigDialog';

function getHealthBadge(health: string) {
  switch (health) {
    case 'ready':
      return <Badge variant="ok" size="sm">Ready</Badge>;
    case 'checking':
      return <Badge variant="info" size="sm">Checking</Badge>;
    case 'disabled':
      return <Badge variant="default" size="sm">Disabled</Badge>;
    case 'not_configured':
      return <Badge variant="warn" size="sm">Not Configured</Badge>;
    default:
      return <Badge variant="danger" size="sm">{health || 'Error'}</Badge>;
  }
}

export function ConnectorsTab() {
  const [connectors, setConnectors] = useState<Connector[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [actionPendingId, setActionPendingId] = useState<string | null>(null);
  const [configConnector, setConfigConnector] = useState<Connector | null>(null);
  const [disconnectConnector, setDisconnectConnector] = useState<Connector | null>(null);

  const fetchConnectors = useCallback(async () => {
    setLoadError(null);
    try {
      const list = await api.listConnectors();
      setConnectors(list);
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : 'Failed to load connectors';
      setLoadError(msg);
      toast.error(msg);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void fetchConnectors();
  }, [fetchConnectors]);

  const handleToggle = async (c: Connector, enabled: boolean) => {
    setActionPendingId(c.id);
    try {
      await api.setConnectorEnabled(c.id, enabled);
      toast.success(`${c.name || c.id} ${enabled ? 'enabled' : 'disabled'}`);
      await fetchConnectors();
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : 'Failed to update connector');
    } finally {
      setActionPendingId(null);
    }
  };

  const handleCheck = async (c: Connector) => {
    setActionPendingId(c.id);
    try {
      const res = await api.checkConnector(c.id);
      toast.success(`${c.name || c.id} health status: ${res.health}`);
      await fetchConnectors();
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : 'Connector check failed');
    } finally {
      setActionPendingId(null);
    }
  };

  const handleSaveConfig = async (connectorId: string, payload: ConnectorConfigurePayload) => {
    setActionPendingId(connectorId);
    try {
      await api.configureConnector(connectorId, payload);
      toast.success(`${connectorId} configured`);
      setConfigConnector(null);
      await fetchConnectors();
      return true;
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : 'Configuration failed');
      return false;
    } finally {
      setActionPendingId(null);
    }
  };

  const handleDisconnect = async () => {
    if (!disconnectConnector) return;
    setActionPendingId(disconnectConnector.id);
    try {
      await api.disconnectConnector(disconnectConnector.id);
      toast.success(`${disconnectConnector.name || disconnectConnector.id} disconnected`);
      setDisconnectConnector(null);
      await fetchConnectors();
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : 'Disconnect failed');
    } finally {
      setActionPendingId(null);
    }
  };

  if (loading) {
    return <div className="p-6 text-xs text-ink-dim">Loading connectors...</div>;
  }

  if (loadError && connectors.length === 0) {
    return (
      <ErrorState
        title="Failed to load connectors"
        message={loadError}
        onRetry={() => {
          setLoading(true);
          void fetchConnectors();
        }}
      />
    );
  }

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
        {connectors.map((c) => {
          const isPending = actionPendingId === c.id;
          const label = c.name || c.id;
          return (
            <div
              key={c.id}
              className="flex flex-col justify-between rounded-lg border border-line bg-panel p-3.5 shadow-sm"
            >
              <div>
                <div className="flex items-center justify-between mb-2">
                  <div className="flex items-center gap-2">
                    <Plug className="h-4 w-4 text-accent" />
                    <span className="font-semibold text-xs text-ink">{label}</span>
                  </div>
                  {getHealthBadge(c.health)}
                </div>
                <p className="text-[11px] text-ink-dim line-clamp-2 mb-2">
                  {c.description || 'External service connector integration.'}
                </p>
                {c.category && (
                  <span className="text-[10px] text-ink-faint font-mono">
                    Category: {c.category}
                  </span>
                )}
              </div>

              <div className="mt-4 flex items-center justify-between border-t border-line/60 pt-2.5">
                <Switch
                  checked={c.enabled}
                  disabled={isPending}
                  aria-label={`Enable ${label}`}
                  onChange={(checked) => void handleToggle(c, checked)}
                />
                <div className="flex items-center gap-1">
                  <Button
                    variant="ghost"
                    size="sm"
                    loading={isPending}
                    onClick={() => void handleCheck(c)}
                    leftIcon={<RefreshCw className="h-3 w-3" />}
                  >
                    Check
                  </Button>
                  <Button
                    variant="ghost"
                    size="sm"
                    disabled={isPending}
                    onClick={() => setConfigConnector(c)}
                    leftIcon={<Key className="h-3 w-3" />}
                  >
                    Configure
                  </Button>
                  <Button
                    variant="ghost"
                    size="sm"
                    disabled={isPending}
                    aria-label={`Disconnect ${label}`}
                    onClick={() => setDisconnectConnector(c)}
                    className="text-danger hover:text-danger hover:bg-danger/10"
                  >
                    <Power className="h-3 w-3" />
                  </Button>
                </div>
              </div>
            </div>
          );
        })}
      </div>

      <ConnectorConfigDialog
        connector={configConnector}
        saving={!!configConnector && actionPendingId === configConnector.id}
        onClose={() => setConfigConnector(null)}
        onSave={handleSaveConfig}
      />

      {disconnectConnector && (
        <Dialog
          open={!!disconnectConnector}
          onClose={() => setDisconnectConnector(null)}
          title="Confirm Disconnect"
        >
          <div className="space-y-3 p-1">
            <p className="text-xs text-ink">
              Are you sure you want to disconnect {disconnectConnector.name || disconnectConnector.id}? Active credentials will be cleared.
            </p>
            <div className="flex justify-end gap-2 pt-2 border-t border-line">
              <Button variant="ghost" size="sm" onClick={() => setDisconnectConnector(null)}>
                Cancel
              </Button>
              <Button
                variant="danger"
                size="sm"
                loading={actionPendingId === disconnectConnector.id}
                onClick={() => void handleDisconnect()}
                leftIcon={<Trash2 className="h-3.5 w-3.5" />}
              >
                Confirm Disconnect
              </Button>
            </div>
          </div>
        </Dialog>
      )}
    </div>
  );
}

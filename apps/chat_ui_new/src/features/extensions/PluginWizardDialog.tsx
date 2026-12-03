import { useEffect, useId, useRef, useState } from 'react';
import { Globe, Plus } from 'lucide-react';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { toast } from '../../components/toast';
import { api } from '../../protocol/api';
import type { DiscoveryResult } from '../../protocol/types';

interface PluginWizardDialogProps {
  open: boolean;
  onClose: () => void;
  onInstalled: () => Promise<void>;
}

export function PluginWizardDialog({
  open,
  onClose,
  onInstalled,
}: PluginWizardDialogProps) {
  const urlId = useId();
  const tokenId = useId();
  const [wizardUrl, setWizardUrl] = useState('');
  const [wizardToken, setWizardToken] = useState('');
  const [discovering, setDiscovering] = useState(false);
  const [installing, setInstalling] = useState(false);
  const [discoveryResult, setDiscoveryResult] = useState<DiscoveryResult | null>(null);
  const discoveryRequestRef = useRef(0);

  useEffect(() => {
    if (!open) {
      discoveryRequestRef.current += 1;
      setWizardUrl('');
      setWizardToken('');
      setDiscoveryResult(null);
      setDiscovering(false);
    }
  }, [open]);

  if (!open) return null;

  const handleClose = () => {
    discoveryRequestRef.current += 1;
    setWizardToken('');
    setWizardUrl('');
    setDiscoveryResult(null);
    onClose();
  };

  const handleDiscover = async () => {
    if (!wizardUrl.trim()) return;
    const requestId = ++discoveryRequestRef.current;
    setDiscovering(true);
    try {
      const result = await api.discoverPlugin(wizardUrl.trim());
      if (requestId === discoveryRequestRef.current) setDiscoveryResult(result);
    } catch (err: unknown) {
      if (requestId === discoveryRequestRef.current) {
        toast.error(err instanceof Error ? err.message : 'Discovery failed');
      }
    } finally {
      if (requestId === discoveryRequestRef.current) setDiscovering(false);
    }
  };

  const canInstall = !!discoveryResult && discoveryResult.ok && !discoveryResult.error;

  const handleInstallDiscovered = async () => {
    if (!canInstall || !discoveryResult) return;
    setInstalling(true);
    try {
      const id =
        discoveryResult.name
          ?.toLowerCase()
          .replace(/[^a-z0-9]+/g, '-')
          .replace(/^-|-$/g, '') || `plugin-${Date.now()}`;
      await api.installPlugin({
        id,
        name: discoveryResult.name || 'Discovered Plugin',
        kind: discoveryResult.plugin_type || 'openapi',
        description: discoveryResult.description || '',
        spec_url: discoveryResult.spec_url,
        spec_raw: discoveryResult.spec_raw,
        base_url: discoveryResult.base_url || wizardUrl.trim(),
        auth_type: discoveryResult.auth_type || 'none',
        ...(discoveryResult.auth_header_name
          ? { header_name: discoveryResult.auth_header_name }
          : {}),
        ...(wizardToken.trim() ? { token: wizardToken.trim() } : {}),
      });
      toast.success('Plugin installed successfully');
      setWizardToken('');
      setWizardUrl('');
      setDiscoveryResult(null);
      await onInstalled();
      onClose();
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : 'Installation failed');
    } finally {
      setInstalling(false);
    }
  };

  return (
    <Dialog open={open} onClose={handleClose} title="Add Plugin from URL">
      <div className="space-y-4 p-1">
        <p className="text-xs text-ink-dim">
          Discover and inspect an OpenAPI spec or Model Context Protocol endpoint URL.
        </p>
        <div className="flex gap-2">
          <input
            id={urlId}
            aria-label="Plugin discovery URL"
            type="text"
            value={wizardUrl}
            onChange={(e) => {
              discoveryRequestRef.current += 1;
              setDiscovering(false);
              setDiscoveryResult(null);
              setWizardUrl(e.target.value);
            }}
            placeholder="https://service.com/openapi.json"
            className="h-8 flex-1 rounded border border-line bg-canvas px-2.5 text-xs text-ink placeholder:text-ink-dim focus:border-accent focus:outline-none"
          />
          <Button
            variant="primary"
            size="sm"
            onClick={() => void handleDiscover()}
            loading={discovering}
            leftIcon={<Globe className="h-3.5 w-3.5" />}
          >
            Discover
          </Button>
        </div>

        {discoveryResult && !canInstall && (
          <div
            role="alert"
            className="rounded border border-danger/30 bg-danger/10 p-3 text-xs text-danger"
          >
            {discoveryResult.error || 'Discovery did not return a valid plugin definition.'}
          </div>
        )}

        {discoveryResult && canInstall && (
          <div className="rounded border border-line bg-canvas p-3 text-xs space-y-2">
            <div className="font-semibold text-ink">{discoveryResult.name || 'Discovered API'}</div>
            <p className="text-[11px] text-ink-dim">{discoveryResult.description}</p>
            <div className="text-[11px] text-ink-dim font-mono">
              Found {discoveryResult.endpoints?.length || 0} callable endpoints ({discoveryResult.auth_type || 'none'}).
            </div>
            {discoveryResult.auth_type && discoveryResult.auth_type !== 'none' && (
              <div className="pt-1">
                <label htmlFor={tokenId} className="block text-[11px] font-medium text-ink mb-1">
                  Auth Credential ({discoveryResult.auth_header_name || discoveryResult.auth_type})
                </label>
                <input
                  id={tokenId}
                  type="password"
                  autoComplete="off"
                  value={wizardToken}
                  onChange={(e) => setWizardToken(e.target.value)}
                  placeholder="Optional token..."
                  className="h-7 w-full rounded border border-line bg-panel px-2 text-xs text-ink placeholder:text-ink-dim focus:border-accent focus:outline-none"
                />
              </div>
            )}
            <div className="max-h-32 overflow-auto divide-y divide-line/40 pt-1 text-[10px] font-mono">
              {discoveryResult.endpoints?.map((ep, i) => (
                <div key={`${ep.method}-${ep.path}-${i}`} className="py-1 flex justify-between gap-2">
                  <span className="text-accent">{ep.method.toUpperCase()}</span>
                  <span className="text-ink truncate">{ep.path}</span>
                </div>
              ))}
            </div>
          </div>
        )}

        <div className="flex justify-end gap-2 pt-2 border-t border-line">
          <Button variant="ghost" size="sm" onClick={handleClose} disabled={installing}>
            Cancel
          </Button>
          <Button
            variant="primary"
            size="sm"
            disabled={!canInstall}
            loading={installing}
            onClick={() => void handleInstallDiscovered()}
            leftIcon={<Plus className="h-3.5 w-3.5" />}
          >
            Install Plugin
          </Button>
        </div>
      </div>
    </Dialog>
  );
}

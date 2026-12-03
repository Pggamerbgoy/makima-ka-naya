import { useEffect, useId, useState } from 'react';
import { Check } from 'lucide-react';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import type { ConnectorConfigurePayload } from '../../protocol/api';
import type { Connector } from '../../protocol/types';

interface ConnectorConfigDialogProps {
  connector: Connector | null;
  saving: boolean;
  onClose: () => void;
  onSave: (connectorId: string, payload: ConnectorConfigurePayload) => Promise<boolean>;
}

export function ConnectorConfigDialog({
  connector,
  saving,
  onClose,
  onSave,
}: ConnectorConfigDialogProps) {
  const tokenId = useId();
  const bridgeId = useId();
  const [credential, setCredential] = useState('');
  const [bridgeUrl, setBridgeUrl] = useState('');
  const [validationError, setValidationError] = useState<string | null>(null);

  useEffect(() => {
    setCredential('');
    setBridgeUrl('');
    setValidationError(null);
  }, [connector?.id]);

  if (!connector) return null;

  const handleClose = () => {
    setCredential('');
    setBridgeUrl('');
    setValidationError(null);
    onClose();
  };

  const handleSubmit = async () => {
    const trimmedCredential = credential.trim();
    if (!trimmedCredential) {
      setValidationError('API key or token is required');
      return;
    }
    const payload: ConnectorConfigurePayload = {
      credential: trimmedCredential,
      ...(bridgeUrl.trim() ? { bridge_url: bridgeUrl.trim() } : {}),
    };
    const ok = await onSave(connector.id, payload);
    if (ok) {
      // Clear secrets immediately from memory (AC 3)
      setCredential('');
      setBridgeUrl('');
      setValidationError(null);
    }
  };

  return (
    <Dialog
      open={!!connector}
      onClose={handleClose}
      title={`Configure ${connector.name || connector.id}`}
    >
      <div className="space-y-3 p-1">
        <p className="text-xs text-ink-dim">
          Provide credentials for this connector. Secrets are masked and never saved in local storage.
        </p>
        <div>
          <label htmlFor={tokenId} className="block text-xs font-semibold text-ink mb-1">
            API Key / Token
          </label>
          <input
            id={tokenId}
            type="password"
            autoComplete="off"
            value={credential}
            onChange={(e) => {
              setCredential(e.target.value);
              if (validationError) setValidationError(null);
            }}
            placeholder="Enter token secret..."
            className="h-8 w-full rounded border border-line bg-canvas px-2.5 text-xs text-ink placeholder:text-ink-dim focus:border-accent focus:outline-none"
          />
          {validationError && (
            <p role="alert" className="mt-1 text-xs text-danger">
              {validationError}
            </p>
          )}
        </div>
        <div>
          <label htmlFor={bridgeId} className="block text-xs font-semibold text-ink mb-1">
            Bridge URL (Optional)
          </label>
          <input
            id={bridgeId}
            type="text"
            value={bridgeUrl}
            onChange={(e) => setBridgeUrl(e.target.value)}
            placeholder="https://api.service.com"
            className="h-8 w-full rounded border border-line bg-canvas px-2.5 text-xs text-ink placeholder:text-ink-dim focus:border-accent focus:outline-none"
          />
        </div>
        <div className="flex justify-end gap-2 pt-2 border-t border-line">
          <Button variant="ghost" size="sm" onClick={handleClose} disabled={saving}>
            Cancel
          </Button>
          <Button
            variant="primary"
            size="sm"
            loading={saving}
            onClick={() => void handleSubmit()}
            leftIcon={<Check className="h-3.5 w-3.5" />}
          >
            Save Credentials
          </Button>
        </div>
      </div>
    </Dialog>
  );
}

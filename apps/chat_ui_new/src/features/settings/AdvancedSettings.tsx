import { useEffect, useId, useRef, useState } from 'react';
import { AlertCircle, Check, RotateCcw, Zap } from 'lucide-react';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import type { UiSettings } from '../../protocol/types';

interface AdvancedSettingsProps {
  settings: UiSettings;
  onChange: (patch: Partial<UiSettings>) => Promise<boolean> | void;
  onReset: () => Promise<boolean>;
}

export function AdvancedSettings({ settings, onChange, onReset }: AdvancedSettingsProps) {
  const wsInputId = useId();
  const [wsDraft, setWsDraft] = useState(settings.ws_url);
  const [resetDialogOpen, setResetDialogOpen] = useState(false);
  const [testingWs, setTestingWs] = useState(false);
  const [wsTestResult, setWsTestResult] = useState<{ ok: boolean; message: string } | null>(null);

  const socketRef = useRef<WebSocket | null>(null);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    setWsDraft(settings.ws_url);
  }, [settings.ws_url]);

  const cleanupTestSocket = () => {
    if (timerRef.current !== null) {
      clearTimeout(timerRef.current);
      timerRef.current = null;
    }
    if (socketRef.current) {
      socketRef.current.onopen = null;
      socketRef.current.onerror = null;
      try {
        socketRef.current.close();
      } catch {
        /* ignore */
      }
      socketRef.current = null;
    }
  };

  useEffect(() => cleanupTestSocket, []);

  const commitWsUrl = () => {
    const next = wsDraft.trim().slice(0, 512);
    if (next !== settings.ws_url) {
      void onChange({ ws_url: next });
    }
  };

  const handleTestWs = () => {
    cleanupTestSocket();
    const url = wsDraft.trim();
    if (!url) {
      setWsTestResult({ ok: false, message: 'WebSocket URL is empty (defaults to origin /ws)' });
      return;
    }
    if (!/^wss?:\/\//i.test(url)) {
      setWsTestResult({ ok: false, message: 'URL must start with ws:// or wss://' });
      return;
    }

    setTestingWs(true);
    setWsTestResult(null);

    try {
      const socket = new WebSocket(url);
      socketRef.current = socket;
      timerRef.current = setTimeout(() => {
        cleanupTestSocket();
        setTestingWs(false);
        setWsTestResult({ ok: false, message: 'Connection timed out after 4 seconds' });
      }, 4000);

      socket.onopen = () => {
        cleanupTestSocket();
        setTestingWs(false);
        setWsTestResult({ ok: true, message: 'Connection successful' });
      };

      socket.onerror = () => {
        cleanupTestSocket();
        setTestingWs(false);
        setWsTestResult({ ok: false, message: 'WebSocket connection failed' });
      };
    } catch (err: unknown) {
      cleanupTestSocket();
      setTestingWs(false);
      setWsTestResult({
        ok: false,
        message: err instanceof Error ? err.message : 'Invalid socket URL',
      });
    }
  };

  return (
    <div className="space-y-4">
      <div>
        <label htmlFor={wsInputId} className="block text-xs font-medium text-ink-dim mb-1">
          Custom WebSocket URL (max 512 chars)
        </label>
        <div className="flex gap-2 max-w-lg">
          <input
            id={wsInputId}
            type="text"
            maxLength={512}
            value={wsDraft}
            onChange={(e) => setWsDraft(e.target.value.slice(0, 512))}
            onBlur={commitWsUrl}
            onKeyDown={(e) => {
              if (e.key === 'Enter') {
                e.preventDefault();
                commitWsUrl();
              }
            }}
            placeholder="ws://127.0.0.1:8080/ws"
            className="h-8 flex-1 rounded-md border border-line bg-raised px-2.5 font-mono text-xs text-ink placeholder:text-ink-dim focus:border-accent focus:outline-none focus:ring-1 focus:ring-accent"
          />
          <Button
            variant="secondary"
            size="sm"
            onClick={handleTestWs}
            loading={testingWs}
            leftIcon={<Zap className="h-3.5 w-3.5" />}
          >
            Test
          </Button>
        </div>
        {wsTestResult && (
          <div
            role="status"
            className={`mt-1.5 flex items-center gap-1.5 text-xs ${
              wsTestResult.ok ? 'text-ok' : 'text-danger'
            }`}
          >
            {wsTestResult.ok ? (
              <Check className="h-3.5 w-3.5" />
            ) : (
              <AlertCircle className="h-3.5 w-3.5" />
            )}
            <span>{wsTestResult.message}</span>
          </div>
        )}
        <p className="mt-1 text-[11px] text-ink-dim">
          Leave blank to default automatically to current host endpoint. Saves on blur or Enter.
        </p>
      </div>

      <div className="pt-4 border-t border-line">
        <span className="block text-xs font-semibold text-ink mb-1">Reset All Configuration</span>
        <p className="text-[11px] text-ink-dim mb-2">
          Revert general, model, voice, and network settings to default system configurations.
        </p>
        <Button
          variant="danger"
          size="sm"
          onClick={() => setResetDialogOpen(true)}
          leftIcon={<RotateCcw className="h-3.5 w-3.5" />}
        >
          Reset to Defaults
        </Button>
      </div>

      <Dialog
        open={resetDialogOpen}
        onClose={() => setResetDialogOpen(false)}
        title="Reset Settings to Defaults"
      >
        <div className="space-y-3 p-1">
          <p className="text-xs text-ink">
            Are you sure you want to reset all preferences, model parameters, and network endpoints to
            defaults? This action cannot be undone.
          </p>
          <div className="flex justify-end gap-2 pt-2 border-t border-line">
            <Button variant="ghost" size="sm" onClick={() => setResetDialogOpen(false)}>
              Cancel
            </Button>
            <Button
              variant="danger"
              size="sm"
              onClick={async () => {
                await onReset();
                setResetDialogOpen(false);
              }}
            >
              Confirm Reset
            </Button>
          </div>
        </div>
      </Dialog>
    </div>
  );
}

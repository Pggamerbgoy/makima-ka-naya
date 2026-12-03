import { useEffect, useMemo, useRef, useState } from 'react';
import {
  Activity,
  AlertCircle,
  Bot,
  Check,
  CheckCircle2,
  Clipboard,
  Cpu,
  Download,
  ExternalLink,
  Gauge,
  Key,
  Mic,
  Plug,
  RefreshCw,
  Search,
  SlidersHorizontal,
  Terminal,
  Trash2,
  Volume2,
  Wrench,
  X,
  Zap,
} from 'lucide-react';
import { api } from '../api';
import { clearSession } from '../session';
import type { Backend, Connector, StreamEvent, ToolInfo, UiSettings, VoiceCapabilities } from '../types';
import { Button, EmptyState, ErrorState, SectionHeader, StatusBadge, Toggle } from './ui';

type Tab = 'models' | 'general' | 'connectors' | 'voice' | 'developer' | 'tools';

const TABS: Array<{ id: Tab; label: string; icon: typeof Cpu }> = [
  { id: 'models', label: 'Models', icon: Cpu },
  { id: 'general', label: 'General', icon: SlidersHorizontal },
  { id: 'connectors', label: 'Connectors', icon: Plug },
  { id: 'voice', label: 'Voice', icon: Volume2 },
  { id: 'developer', label: 'Developer', icon: Terminal },
  { id: 'tools', label: 'Tools', icon: Wrench },
];

type Props = {
  tab: Tab;
  setTab: (tab: Tab) => void;
  settings: UiSettings;
  backends: Backend[];
  connectors: Connector[];
  tools: ToolInfo[];
  debugEvents: StreamEvent[];
  apiError?: string;
  onClose: () => void;
  onRefresh: () => Promise<void>;
  onSettingsChange: (patch: Partial<UiSettings>) => Promise<void>;
  onConnectorChange: (id: string, enabled: boolean) => Promise<void>;
  onConnectorCheck: (id: string) => Promise<void>;
  onConnectorConfigure?: (id: string, credential: string, bridgeUrl?: string) => Promise<unknown>;
  onConnectorDisconnect?: (id: string) => Promise<unknown>;
  onToolChange: (name: string, enabled: boolean) => Promise<void>;
  onToolCheck: (name: string) => Promise<void>;
  onReset: () => Promise<void>;
};

export function SettingsModal({
  tab,
  setTab,
  settings,
  backends,
  connectors,
  tools,
  debugEvents,
  apiError = '',
  onClose,
  onRefresh,
  onSettingsChange,
  onConnectorChange,
  onConnectorCheck,
  onConnectorConfigure,
  onConnectorDisconnect,
  onToolChange,
  onToolCheck,
  onReset,
}: Props) {
  const [query, setQuery] = useState('');
  const [category, setCategory] = useState('all');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [voiceCapabilities, setVoiceCapabilities] = useState<VoiceCapabilities | null>(null);
  const [micState, setMicState] = useState<'unknown' | 'ready' | 'blocked'>('unknown');
  const [health, setHealth] = useState('Not checked');
  const [configuringId, setConfiguringId] = useState<string | null>(null);
  const [credentialInput, setCredentialInput] = useState('');
  const [bridgeUrlInput, setBridgeUrlInput] = useState('');
  const [authLoading, setAuthLoading] = useState(false);
  const [authError, setAuthError] = useState('');
  const [confirmReset, setConfirmReset] = useState(false);

  const dialogRef = useRef<HTMLDivElement>(null);
  const closeRef = useRef(onClose);
  useEffect(() => {
    closeRef.current = onClose;
  }, [onClose]);

  useEffect(() => {
    const prevFocus = document.activeElement as HTMLElement | null;
    const dialog = dialogRef.current;
    if (!dialog) return undefined;

    const focusable = () =>
      Array.from(
        dialog.querySelectorAll<HTMLElement>(
          'button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), a[href], [tabindex]:not([tabindex="-1"])',
        ),
      );
    focusable()[0]?.focus();

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        closeRef.current();
        return;
      }
      if (event.key !== 'Tab') return;
      const items = focusable();
      if (!items.length) return;
      const first = items[0];
      const last = items[items.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };

    dialog.addEventListener('keydown', handleKeyDown);
    return () => {
      dialog.removeEventListener('keydown', handleKeyDown);
      prevFocus?.focus?.();
    };
  }, []);

  const selectedTab = TABS.find((item) => item.id === tab) ?? TABS[0];
  const categories = useMemo(
    () => [...new Set(tools.map((tool) => tool.category).filter(Boolean))],
    [tools],
  );
  const filteredTools = useMemo(
    () =>
      tools.filter((tool) => {
        const name = tool.function?.name ?? '';
        const description = tool.function?.description ?? '';
        return (
          `${name} ${description}`.toLowerCase().includes(query.toLowerCase()) &&
          (category === 'all' || tool.category === category)
        );
      }),
    [category, query, tools],
  );

  useEffect(() => {
    if (tab === 'voice') {
      api
        .voiceCapabilities()
        .then(setVoiceCapabilities)
        .catch(() => setVoiceCapabilities(null));
    }
  }, [tab]);

  const save = async (patch: Partial<UiSettings>) => {
    setSaving(true);
    setError('');
    try {
      await onSettingsChange(patch);
    } catch (exception) {
      setError(exception instanceof Error ? exception.message : 'Setting could not be saved.');
    } finally {
      setSaving(false);
    }
  };

  const checkMic = async () => {
    try {
      if (!navigator.mediaDevices?.getUserMedia) {
        throw new Error('This browser does not expose microphone access.');
      }
      const mediaStream = await navigator.mediaDevices.getUserMedia({ audio: true });
      mediaStream.getTracks().forEach((track) => track.stop());
      setMicState('ready');
    } catch {
      setMicState('blocked');
    }
  };

  const exportDiagnostics = async () => {
    try {
      const payload = await api.diagnostics();
      const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = 'makima-diagnostics.json';
      anchor.click();
      URL.revokeObjectURL(url);
    } catch (exception) {
      setError(exception instanceof Error ? exception.message : 'Diagnostics export failed.');
    }
  };

  const clearSessions = () => {
    clearSession();
    localStorage.removeItem('makima.current_session');
    window.location.reload();
  };

  const refresh = async () => {
    setSaving(true);
    setError('');
    try {
      await onRefresh();
    } catch (exception) {
      setError(exception instanceof Error ? exception.message : 'Refresh failed.');
    } finally {
      setSaving(false);
    }
  };

  const startConfiguring = (id: string) => {
    if (configuringId === id) {
      setConfiguringId(null);
      return;
    }
    setConfiguringId(id);
    setCredentialInput('');
    setBridgeUrlInput('');
    setAuthError('');
  };

  const handleAuthorize = async (id: string) => {
    if (!credentialInput.trim()) return;
    setAuthLoading(true);
    setAuthError('');
    try {
      if (onConnectorConfigure) {
        await onConnectorConfigure(id, credentialInput.trim(), bridgeUrlInput.trim() || undefined);
      } else {
        await api.configureConnector(id, credentialInput.trim(), bridgeUrlInput.trim() || undefined);
        await onRefresh();
      }
      setConfiguringId(null);
      setCredentialInput('');
      setBridgeUrlInput('');
    } catch (exception) {
      setAuthError(exception instanceof Error ? exception.message : 'Authorization failed.');
    } finally {
      setAuthLoading(false);
    }
  };

  const handleDisconnect = async (id: string) => {
    setAuthLoading(true);
    setAuthError('');
    try {
      if (onConnectorDisconnect) {
        await onConnectorDisconnect(id);
      } else {
        await api.disconnectConnector(id);
        await onRefresh();
      }
      setConfiguringId(null);
      setCredentialInput('');
      setBridgeUrlInput('');
    } catch (exception) {
      setAuthError(exception instanceof Error ? exception.message : 'Disconnect failed.');
    } finally {
      setAuthLoading(false);
    }
  };

  const readyBackends = backends.filter((b) => b.available).length;
  const liveModelCatalog =
    (voiceCapabilities?.live_models ?? []).length > 0
      ? voiceCapabilities!.live_models!
      : [
          { id: 'gemini-3.8-live', name: 'Gemini 3.8 Live (Recommended)' },
          { id: 'gemini-2.5-flash-native-audio-latest', name: 'Gemini 2.5 Flash Native Audio' },
          { id: 'gemini-3.1-flash-live-preview', name: 'Gemini 3.1 Flash Live Preview' },
          { id: 'gemini-3.8-live-extended-thinking', name: 'Gemini 3.8 Live Extended Thinking' },
        ];

  return (
    <div
      className="mk-modal-backdrop"
      onMouseDown={(event) => event.target === event.currentTarget && onClose()}
    >
      <div
        ref={dialogRef}
        className="mk-modal mk-settings-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="makima-settings-title"
      >
        <div className="mk-modal-head">
          <div className="mk-modal-head-copy">
            <span className="mk-modal-kicker">Makima Runtime &amp; Preferences</span>
            <h2 id="makima-settings-title">{selectedTab.label}</h2>
          </div>
          <div className="mk-modal-head-actions">
            <Button onClick={() => void refresh()} disabled={saving}>
              <RefreshCw className={saving ? 'mk-spin' : ''} size={14} aria-hidden="true" />
              <span>Refresh</span>
            </Button>
            {confirmReset ? (
              <div className="mk-inline-confirm">
                <Button
                  className="is-danger"
                  onClick={() => {
                    setConfirmReset(false);
                    void onReset();
                  }}
                >
                  <span>Confirm reset</span>
                </Button>
                <Button onClick={() => setConfirmReset(false)}>Cancel</Button>
              </div>
            ) : (
              <Button className="is-danger" onClick={() => setConfirmReset(true)}>
                <Trash2 size={14} aria-hidden="true" />
                <span>Reset defaults</span>
              </Button>
            )}
            <Button onClick={onClose} aria-label="Close settings" title="Close settings">
              <X size={16} aria-hidden="true" />
            </Button>
          </div>
        </div>

        <nav className="mk-modal-tabs" role="tablist" aria-label="Settings sections">
          {TABS.map(({ id, label, icon: Icon }) => {
            const active = tab === id;
            return (
              <button
                key={id}
                type="button"
                role="tab"
                aria-selected={active}
                className={`mk-modal-tab ${active ? 'is-active' : ''}`}
                onClick={() => setTab(id)}
              >
                <Icon size={15} aria-hidden="true" />
                <span>{label}</span>
                {id === 'models' && backends.length > 0 && (
                  <span className="mk-tab-count">{readyBackends}</span>
                )}
              </button>
            );
          })}
        </nav>

        {error && (
          <div className="mk-modal-alert">
            <ErrorState text={error} />
          </div>
        )}

        <div className="mk-modal-body">
          {tab === 'models' && (
            <section className="mk-settings-section">
              <SectionHeader
                eyebrow="Provider Routing"
                title="Available models"
                description="Select the primary model for your next request. Credentials remain server-side."
              />
              <div className="mk-model-summary">
                <StatusBadge
                  value={`${readyBackends} available`}
                  tone={readyBackends > 0 ? 'good' : 'bad'}
                />
                <span>Automatic fallback cascade stays active on quota or network errors.</span>
              </div>
              {backends.length ? (
                <div className="mk-settings-list">
                  {backends.map((backend, index) => (
                    <div
                      className={`mk-list-row ${backend.available ? '' : 'is-muted'}`}
                      key={backend.id}
                    >
                      <div className="mk-list-copy">
                        <div className="mk-list-title">
                          <Bot size={15} className="mk-accent-icon shrink-0" aria-hidden="true" />
                          <strong>{backend.model || backend.id}</strong>
                          {index < 5 && <span className="mk-chip-mini accent">Tier {index + 1}</span>}
                        </div>
                        <small>
                          {backend.adapter} · {backend.latency_tier ?? 'standard'} ·{' '}
                          {backend.available
                            ? 'Ready for requests'
                            : backend.quota_exhausted
                              ? 'Quota exhausted'
                              : backend.status || 'Unavailable'}
                        </small>
                      </div>
                      <div className="mk-list-actions">
                        <StatusBadge
                          value={
                            backend.available
                              ? 'Ready'
                              : backend.quota_exhausted
                                ? 'Exhausted'
                                : 'Offline'
                          }
                          tone={
                            backend.available ? 'good' : backend.quota_exhausted ? 'warn' : 'bad'
                          }
                        />
                        <input
                          aria-label={`Use ${backend.model || backend.id}`}
                          type="radio"
                          name="backend"
                          checked={settings.active_backend === backend.id}
                          onChange={() => void save({ active_backend: backend.id })}
                          disabled={!backend.available}
                        />
                      </div>
                    </div>
                  ))}
                </div>
              ) : apiError ? (
                <ErrorState text={apiError} onRetry={() => void refresh()} />
              ) : (
                <div className="mk-loading-stack" aria-label="Loading providers">
                  <span />
                  <span />
                  <span />
                </div>
              )}
            </section>
          )}

          {tab === 'general' && (
            <section className="mk-settings-section">
              <SectionHeader
                eyebrow="Behavior"
                title="General & persona"
                description="Configure appearance palette, persona directives, response density, and local persistence."
              />
              <div className="mk-form-grid">
                <label className="mk-field">
                  <span>Theme</span>
                  <select
                    value={settings.theme}
                    onChange={(event) =>
                      void save({ theme: event.target.value as UiSettings['theme'] })
                    }
                  >
                    <option value="dark">Obsidian Blueprint (Dark)</option>
                    <option value="light">Porcelain Drafting Paper (Light)</option>
                  </select>
                </label>
                <label className="mk-field">
                  <span>Persona</span>
                  <select
                    value={settings.persona}
                    onChange={(event) => void save({ persona: event.target.value })}
                  >
                    <option value="Makima">Makima</option>
                    <option value="general">General assistant</option>
                    <option value="coder">Software architect</option>
                    <option value="researcher">Research analyst</option>
                    <option value="creative">Creative strategist</option>
                  </select>
                </label>
                <label className="mk-field">
                  <span>Language</span>
                  <select
                    value={settings.language}
                    onChange={(event) => void save({ language: event.target.value })}
                  >
                    <option value="en">English</option>
                    <option value="hi">Hindi</option>
                    <option value="auto">Auto</option>
                  </select>
                </label>
                <label className="mk-field">
                  <span>Max turns</span>
                  <input
                    type="number"
                    min="1"
                    max="100"
                    value={settings.max_turns}
                    onChange={(event) =>
                      void save({
                        max_turns: Math.max(1, Math.min(100, Number(event.target.value))),
                      })
                    }
                  />
                </label>
                <label className="mk-field">
                  <span>Temperature</span>
                  <input
                    type="number"
                    min="0"
                    max="2"
                    step="0.1"
                    value={settings.temperature}
                    onChange={(event) =>
                      void save({
                        temperature: Math.max(0, Math.min(2, Number(event.target.value))),
                      })
                    }
                  />
                </label>
                <label className="mk-field">
                  <span>Response density</span>
                  <select
                    value={settings.response_density}
                    onChange={(event) =>
                      void save({
                        response_density: event.target.value as UiSettings['response_density'],
                      })
                    }
                  >
                    <option value="compact">Compact</option>
                    <option value="balanced">Balanced</option>
                    <option value="detailed">Detailed</option>
                  </select>
                </label>
              </div>

              <label className="mk-field mk-field-full">
                <span>Custom instructions</span>
                <textarea
                  rows={4}
                  maxLength={8000}
                  value={settings.system_prompt}
                  onChange={(event) => void save({ system_prompt: event.target.value })}
                  placeholder="Add directives that should shape every response..."
                />
              </label>

              <div className="mk-setting-row">
                <div className="mk-list-copy">
                  <strong>Local session persistence</strong>
                  <small>Keep preferences and recent dialogue cache on this device.</small>
                </div>
                <Toggle
                  checked={settings.local_session_persistence}
                  onChange={(value) => void save({ local_session_persistence: value })}
                  label="Local session persistence"
                />
              </div>
            </section>
          )}

          {tab === 'connectors' && (
            <section className="mk-settings-section">
              <SectionHeader
                eyebrow="App Connectors"
                title="External integrations"
                description="Authorize external integrations. Secrets stay stored securely on your backend server."
              />
              {connectors.length ? (
                <div className="mk-settings-list">
                  {connectors.map((connector) => {
                    const label = connector.name || connector.id;
                    const isEditing = configuringId === connector.id;
                    return (
                      <div
                        className={`mk-connector-card ${isEditing ? 'is-configuring' : ''}`}
                        key={connector.id}
                      >
                        <div className="mk-connector-main">
                          <div className="mk-connector-icon">
                            <Plug size={16} aria-hidden="true" />
                          </div>
                          <div className="mk-list-copy">
                            <div className="mk-list-title">
                              <strong>{label}</strong>
                              <StatusBadge
                                value={
                                  connector.configured
                                    ? 'Connected'
                                    : connector.health === 'disabled'
                                      ? 'Disabled'
                                      : 'Needs setup'
                                }
                                tone={
                                  connector.configured
                                    ? 'good'
                                    : connector.health === 'disabled'
                                      ? 'neutral'
                                      : 'warn'
                                }
                              />
                            </div>
                            <small>{connector.description}</small>
                            <small className="mk-mono-meta">
                              {connector.category || 'integration'} ·{' '}
                              {connector.auth_type || 'backend authorization'}
                            </small>
                            {connector.detail && <small>{connector.detail}</small>}
                          </div>
                          <div className="mk-list-actions">
                            <Button
                              className={connector.configured ? '' : 'is-active'}
                              onClick={() => startConfiguring(connector.id)}
                              title={
                                connector.configured ? `Edit ${label}` : `Authorize ${label}`
                              }
                            >
                              <Key size={13} aria-hidden="true" />
                              <span>{connector.configured ? 'Edit' : 'Authorize'}</span>
                            </Button>
                            <Button
                              onClick={() => void onConnectorCheck(connector.id)}
                              title={`Check ${label}`}
                            >
                              <Activity size={13} aria-hidden="true" />
                              <span>Check</span>
                            </Button>
                            <Toggle
                              checked={connector.enabled}
                              onChange={(value) => void onConnectorChange(connector.id, value)}
                              label={`Enable ${label}`}
                            />
                          </div>
                        </div>

                        {isEditing && (
                          <div
                            className="mk-connector-auth"
                            role="region"
                            aria-label={`Configure ${label}`}
                          >
                            <div className="mk-connector-auth-head">
                              <div className="mk-list-title">
                                <Key size={13} className="mk-accent-icon" aria-hidden="true" />
                                <strong>Setup {label}</strong>
                              </div>
                              <Button
                                onClick={() => setConfiguringId(null)}
                                aria-label="Cancel setup"
                              >
                                <X size={13} aria-hidden="true" />
                              </Button>
                            </div>
                            <div className="mk-connector-fields">
                              {connector.id === 'github' ? (
                                <>
                                  <label className="mk-field">
                                    <span>GitHub Personal Access Token</span>
                                    <input
                                      type="password"
                                      value={credentialInput}
                                      onChange={(e) => setCredentialInput(e.target.value)}
                                      placeholder="ghp_... or github_pat_..."
                                      autoFocus
                                      disabled={authLoading}
                                      onKeyDown={(e) => {
                                        if (e.key === 'Enter') void handleAuthorize(connector.id);
                                      }}
                                    />
                                  </label>
                                  <p className="mk-auth-hint">
                                    Generate a token at{' '}
                                    <a
                                      href="https://github.com/settings/tokens"
                                      target="_blank"
                                      rel="noopener noreferrer"
                                    >
                                      github.com/settings/tokens{' '}
                                      <ExternalLink size={11} aria-hidden="true" />
                                    </a>{' '}
                                    with <code>repo</code> and <code>read:user</code> scopes.
                                  </p>
                                </>
                              ) : connector.id === 'whatsapp' ? (
                                <>
                                  <label className="mk-field">
                                    <span>Phone Number (with country code)</span>
                                    <input
                                      type="text"
                                      value={credentialInput}
                                      onChange={(e) => setCredentialInput(e.target.value)}
                                      placeholder="+1 234 567 8900"
                                      autoFocus
                                      disabled={authLoading}
                                      onKeyDown={(e) => {
                                        if (e.key === 'Enter') void handleAuthorize(connector.id);
                                      }}
                                    />
                                  </label>
                                  <label className="mk-field">
                                    <span>Bridge Server URL (optional)</span>
                                    <input
                                      type="text"
                                      value={bridgeUrlInput}
                                      onChange={(e) => setBridgeUrlInput(e.target.value)}
                                      placeholder="http://localhost:3000"
                                      disabled={authLoading}
                                    />
                                  </label>
                                  <p className="mk-auth-hint">
                                    Pair your WhatsApp Web session or link a local bridge instance.
                                  </p>
                                </>
                              ) : (
                                <>
                                  <label className="mk-field">
                                    <span>
                                      {connector.auth_type === 'token'
                                        ? 'Access Token / Secret Key'
                                        : 'Credentials'}
                                    </span>
                                    <input
                                      type="password"
                                      value={credentialInput}
                                      onChange={(e) => setCredentialInput(e.target.value)}
                                      placeholder="Enter secret or API key"
                                      autoFocus
                                      disabled={authLoading}
                                      onKeyDown={(e) => {
                                        if (e.key === 'Enter') void handleAuthorize(connector.id);
                                      }}
                                    />
                                  </label>
                                  <p className="mk-auth-hint">
                                    Token is verified and stored strictly on the backend host.
                                  </p>
                                </>
                              )}
                            </div>

                            {authError && (
                              <div className="mk-inline-error" role="alert">
                                <AlertCircle size={13} aria-hidden="true" />
                                <span>{authError}</span>
                              </div>
                            )}

                            <div className="mk-connector-auth-actions">
                              {connector.configured && (
                                <Button
                                  className="is-danger"
                                  onClick={() => void handleDisconnect(connector.id)}
                                  disabled={authLoading}
                                >
                                  <Trash2 size={13} aria-hidden="true" />
                                  <span>Disconnect</span>
                                </Button>
                              )}
                              <div className="mk-connector-auth-right">
                                <Button
                                  onClick={() => setConfiguringId(null)}
                                  disabled={authLoading}
                                >
                                  Cancel
                                </Button>
                                <Button
                                  className="is-primary"
                                  onClick={() => void handleAuthorize(connector.id)}
                                  disabled={authLoading || !credentialInput.trim()}
                                >
                                  {authLoading ? (
                                    <RefreshCw className="mk-spin" size={13} aria-hidden="true" />
                                  ) : (
                                    <Check size={13} aria-hidden="true" />
                                  )}
                                  <span>
                                    {authLoading ? 'Verifying...' : 'Authorize & Connect'}
                                  </span>
                                </Button>
                              </div>
                            </div>
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              ) : apiError ? (
                <ErrorState text={apiError} onRetry={() => void refresh()} />
              ) : (
                <div className="mk-loading-stack">
                  <span />
                  <span />
                  <span />
                </div>
              )}
            </section>
          )}

          {tab === 'voice' && (
            <section className="mk-settings-section">
              <SectionHeader
                eyebrow="Gemini Live"
                title="Voice pipeline"
                description="Hands-free Jarvis Mode with continuous listening, wake words, and follow-up turns."
              />

              <div className="mk-voice-card">
                <div className="mk-voice-orb" aria-hidden="true">
                  <Mic size={20} />
                </div>
                <div className="mk-list-copy">
                  <strong>
                    {settings.voice_model || voiceCapabilities?.model || 'Gemini Live'}
                  </strong>
                  <small>
                    {voiceCapabilities?.server_ready
                      ? 'Server voice bridge is active'
                      : 'Server key not detected; bridge reports exact configuration status.'}
                  </small>
                </div>
                <StatusBadge
                  value={voiceCapabilities?.server_ready ? 'Ready' : 'Needs setup'}
                  tone={voiceCapabilities?.server_ready ? 'good' : 'warn'}
                />
              </div>

              <div className="mk-settings-list">
                <div className="mk-setting-row">
                  <div className="mk-list-copy">
                    <strong>Live Voice Model</strong>
                    <small>Multimodal Gemini Live model identifier.</small>
                  </div>
                  <select
                    aria-label="Live Voice Model"
                    value={settings.voice_model || voiceCapabilities?.model || 'gemini-3.8-live'}
                    onChange={(event) => void save({ voice_model: event.target.value })}
                  >
                    {liveModelCatalog.map((m) => (
                      <option value={m.id} key={m.id}>
                        {m.name} ({m.id})
                      </option>
                    ))}
                  </select>
                </div>

                <div className="mk-setting-row">
                  <div className="mk-list-copy">
                    <strong>Custom Model ID Override</strong>
                    <small>Override with an unlisted or preview Gemini Live model ID.</small>
                  </div>
                  <input
                    aria-label="Custom Voice Model ID"
                    type="text"
                    placeholder="gemini-2.5-flash-native-audio-latest"
                    value={settings.voice_model || ''}
                    onChange={(event) => void save({ voice_model: event.target.value.trim() })}
                  />
                </div>

                <div className="mk-setting-row">
                  <div className="mk-list-copy">
                    <strong>Jarvis Mode (Hands-Free Always Listening)</strong>
                    <small>Passive background wake-word listening without clicks.</small>
                  </div>
                  <Toggle
                    checked={Boolean(settings.jarvis_mode)}
                    onChange={(value) => void save({ jarvis_mode: value })}
                    label="Jarvis Mode"
                  />
                </div>

                <div className="mk-setting-row">
                  <div className="mk-list-copy">
                    <strong>Auto-listen on open</strong>
                    <small>Start passive ambient listener when workspace loads.</small>
                  </div>
                  <Toggle
                    checked={Boolean(settings.auto_listen_on_start)}
                    onChange={(value) => void save({ auto_listen_on_start: value })}
                    label="Auto listen on open"
                  />
                </div>

                <div className="mk-setting-row">
                  <div className="mk-list-copy">
                    <strong>
                      Follow-up window{' '}
                      <output className="mk-mono-meta">({settings.followup_window_s ?? 10}s)</output>
                    </strong>
                    <small>Keep live capture active after Makima replies.</small>
                  </div>
                  <input
                    aria-label="Follow-up window seconds"
                    type="range"
                    min="5"
                    max="25"
                    step="1"
                    value={settings.followup_window_s ?? 10}
                    onChange={(event) =>
                      void save({ followup_window_s: Number(event.target.value) })
                    }
                  />
                </div>

                <div className="mk-setting-row">
                  <div className="mk-list-copy">
                    <strong>Wake words</strong>
                    <small>Recognizes “Makima”, “Hey Makima”, “Jarvis”, or “Suno Makima”.</small>
                  </div>
                  <StatusBadge value="Active" tone="good" />
                </div>

                <div className="mk-setting-row">
                  <div className="mk-list-copy">
                    <strong>Read aloud responses</strong>
                    <small>Speak standard chat replies via browser speech synthesis.</small>
                  </div>
                  <Toggle
                    checked={settings.read_aloud}
                    onChange={(value) => void save({ read_aloud: value })}
                    label="Read aloud responses"
                  />
                </div>
              </div>

              <div className="mk-form-grid">
                <label className="mk-field">
                  <span>Voice profile</span>
                  <select
                    value={settings.voice_name}
                    onChange={(event) => void save({ voice_name: event.target.value })}
                  >
                    {(voiceCapabilities?.voices ?? ['Aoede', 'Kore', 'Puck', 'Fenrir', 'Charon']).map(
                      (voice) => (
                        <option value={voice} key={voice}>
                          {voice}
                        </option>
                      ),
                    )}
                  </select>
                </label>
                <label className="mk-field">
                  <span>
                    Playback speed <output className="mk-mono-meta">{settings.voice_speed.toFixed(1)}x</output>
                  </span>
                  <input
                    type="range"
                    min="0.5"
                    max="2"
                    step="0.1"
                    value={settings.voice_speed}
                    onChange={(event) => void save({ voice_speed: Number(event.target.value) })}
                  />
                </label>
              </div>

              <div className="mk-voice-check-row">
                <StatusBadge
                  value={
                    micState === 'ready'
                      ? 'Microphone ready'
                      : micState === 'blocked'
                        ? 'Microphone blocked'
                        : 'Permission not checked'
                  }
                  tone={micState === 'ready' ? 'good' : micState === 'blocked' ? 'bad' : 'neutral'}
                />
                <Button onClick={() => void checkMic()}>
                  <Mic size={14} aria-hidden="true" />
                  <span>Check microphone</span>
                </Button>
              </div>

              <p className="mk-notice-bar">
                <Zap size={14} className="mk-accent-icon shrink-0" aria-hidden="true" />
                <span>Grant microphone permission once to enable continuous hands-free mode.</span>
              </p>
            </section>
          )}

          {tab === 'developer' && (
            <section className="mk-settings-section">
              <SectionHeader
                eyebrow="Diagnostics"
                title="Developer & network"
                description="Inspect local runtime endpoints and event streams without exposing secrets."
              />

              <label className="mk-field mk-field-full">
                <span>WebSocket URL</span>
                <input
                  value={settings.ws_url}
                  onChange={(event) => void save({ ws_url: event.target.value })}
                />
              </label>

              <div className="mk-dev-actions">
                <Button onClick={() => void refresh()}>
                  <RefreshCw size={14} aria-hidden="true" />
                  <span>Reconnect / refresh</span>
                </Button>
                <Button
                  onClick={() =>
                    void api
                      .health()
                      .then((value) => setHealth(`${value.status} · v${value.version}`))
                      .catch(() => setHealth('API unavailable'))
                  }
                >
                  <Gauge size={14} aria-hidden="true" />
                  <span>Check API</span>
                  <span className="mk-mono-meta">{health}</span>
                </Button>
                <Button onClick={() => void exportDiagnostics()}>
                  <Download size={14} aria-hidden="true" />
                  <span>Export diagnostics</span>
                </Button>
                <Button
                  onClick={() =>
                    navigator.clipboard?.writeText(JSON.stringify(debugEvents.slice(-50), null, 2))
                  }
                >
                  <Clipboard size={14} aria-hidden="true" />
                  <span>Copy events</span>
                </Button>
                <Button className="is-danger" onClick={clearSessions}>
                  <Trash2 size={14} aria-hidden="true" />
                  <span>Clear local sessions</span>
                </Button>
              </div>

              <pre className="mk-debug-stream">
                {debugEvents.length ? (
                  debugEvents.slice(-30).map((event, index) => (
                    <code key={index}>{JSON.stringify(event)}</code>
                  ))
                ) : (
                  <span className="mk-mono-meta">No debug events recorded yet.</span>
                )}
              </pre>
            </section>
          )}

          {tab === 'tools' && (
            <section className="mk-settings-section">
              <SectionHeader
                eyebrow="Registry"
                title="Tools & safety"
                description="Toggle active tools and review approval risk levels before agent execution."
              />

              <div className="mk-workspace-toolbar">
                <Search size={14} className="mk-muted-icon shrink-0" aria-hidden="true" />
                <input
                  aria-label="Search tools"
                  placeholder="Search tools or descriptions..."
                  value={query}
                  onChange={(event) => setQuery(event.target.value)}
                />
                <select
                  aria-label="Filter tools by category"
                  value={category}
                  onChange={(event) => setCategory(event.target.value)}
                >
                  <option value="all">All categories</option>
                  {categories.map((item) => (
                    <option key={item} value={item}>
                      {item}
                    </option>
                  ))}
                </select>
              </div>

              {filteredTools.length ? (
                <div className="mk-settings-list">
                  {filteredTools.map((tool) => {
                    const name = tool.function?.name ?? '';
                    return (
                      <div className="mk-list-row" key={name}>
                        <div className="mk-connector-icon">
                          <Wrench size={15} aria-hidden="true" />
                        </div>
                        <div className="mk-list-copy">
                          <div className="mk-list-title">
                            <strong>{name}</strong>
                            {tool.is_destructive && (
                              <span className="mk-chip-status warn">Approval risk</span>
                            )}
                          </div>
                          <small>{tool.function?.description || 'Registered Makima tool'}</small>
                          <small className="mk-mono-meta">
                            {tool.category} · {tool.live ? 'Live registry' : 'Unavailable'}
                          </small>
                        </div>
                        <div className="mk-list-actions">
                          <Button
                            onClick={() => void onToolCheck(name)}
                            title={`Check ${name} status`}
                          >
                            <CheckCircle2 size={13} aria-hidden="true" />
                            <span>Check</span>
                          </Button>
                          <Toggle
                            checked={tool.enabled}
                            onChange={(value) => void onToolChange(name, value)}
                            label={`Enable ${name}`}
                          />
                        </div>
                      </div>
                    );
                  })}
                </div>
              ) : (
                <EmptyState text="No tools match this filter." />
              )}
            </section>
          )}
        </div>
      </div>
    </div>
  );
}

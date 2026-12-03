import { useCallback, useEffect, useRef, useState } from 'react';
import {
  AlertCircle,
  Check,
  CheckCircle2,
  Coins,
  Database,
  ExternalLink,
  Eye,
  EyeOff,
  GitBranch,
  Globe,
  Key,
  Layers,
  Loader2,
  Newspaper,
  Plus,
  Puzzle,
  RefreshCw,
  Search,
  Store,
  Terminal,
  Trash2,
  Wrench,
  X,
  Zap,
} from 'lucide-react';
import { api, userFacingError } from '../api';
import type { DiscoveryResult, PluginCatalogItem, PluginItem } from '../types';
import { Button, EmptyState, Toggle } from './ui';
import { ErrorBoundary } from './ErrorBoundary';

function getDisplayUrl(val: unknown): string {
  if (!val) return '';
  if (typeof val === 'string') return val;
  if (typeof val === 'object' && val !== null) {
    const obj = val as Record<string, unknown>;
    if (typeof obj.url === 'string') return obj.url;
    if (typeof obj.link === 'string') return obj.link;
  }
  return '';
}

function safeExternalUrl(rawUrl: string): string | undefined {
  if (!rawUrl) return undefined;
  try {
    const parsed = new URL(rawUrl, window.location.href);
    const local = parsed.hostname === '127.0.0.1' || parsed.hostname === 'localhost';
    if (parsed.protocol === 'https:' || (parsed.protocol === 'http:' && local)) {
      return parsed.href;
    }
  } catch {
    return undefined;
  }
  return undefined;
}

function resolveFallbackIcon(id: string, kind?: string, category?: string) {
  const key = `${id} ${kind ?? ''} ${category ?? ''}`.toLowerCase();
  if (key.includes('github') || key.includes('git')) return GitBranch;
  if (key.includes('sqlite') || key.includes('db') || key.includes('database')) return Database;
  if (key.includes('coin') || key.includes('finance')) return Coins;
  if (key.includes('news')) return Newspaper;
  if (key.includes('weather') || key.includes('fetch') || key.includes('openapi') || key.includes('web')) return Globe;
  return Puzzle;
}

function PluginLogo({
  id = '',
  kind,
  category,
  icon,
  homepage,
  baseUrl,
  name,
}: {
  id?: string;
  kind?: string;
  category?: string;
  icon?: string;
  homepage?: string;
  baseUrl?: string;
  name: string;
}) {
  const [imgFailed, setImgFailed] = useState(false);

  const isUrl =
    typeof icon === 'string' &&
    (icon.startsWith('https://') ||
      icon.startsWith('http://localhost') ||
      icon.startsWith('http://127.0.0.1') ||
      icon.startsWith('data:image/') ||
      icon.startsWith('/'));

  const linkUrl = safeExternalUrl(getDisplayUrl(homepage || baseUrl));
  let domain = '';
  if (linkUrl) {
    try {
      domain = new URL(linkUrl).hostname;
    } catch {
      domain = '';
    }
  }
  const domainFavicon =
    domain && domain !== 'localhost' && domain !== '127.0.0.1'
      ? `https://www.google.com/s2/favicons?domain=${encodeURIComponent(domain)}&sz=64`
      : '';

  const activeImgSrc = !imgFailed && isUrl ? icon : !imgFailed && domainFavicon ? domainFavicon : null;
  const FallbackIcon = resolveFallbackIcon(id, kind, category);

  return (
    <div className="mk-plugin-logo">
      {activeImgSrc ? (
        <img
          src={activeImgSrc}
          alt={`${name} icon`}
          loading="lazy"
          onError={() => setImgFailed(true)}
        />
      ) : (
        <FallbackIcon size={18} className="mk-accent-icon" aria-hidden="true" />
      )}
    </div>
  );
}

type Tab = 'connect' | 'installed' | 'marketplace' | 'claude';

type Props = {
  isOpen: boolean;
  onClose: () => void;
  onToolsUpdated?: () => Promise<void>;
};

const FALLBACK_CATALOG: PluginCatalogItem[] = [
  {
    id: 'open_meteo',
    name: 'Open-Meteo Weather',
    category: 'Data & Environment',
    kind: 'openapi',
    description:
      'Accurate worldwide weather forecast, temperature, humidity, wind, and precipitation. No API key needed.',
    author: 'Open-Meteo',
    homepage: 'https://open-meteo.com',
    base_url: 'https://api.open-meteo.com',
    auth_type: 'none',
  },
  {
    id: 'coingecko',
    name: 'CoinGecko Crypto',
    category: 'Finance & Web3',
    kind: 'openapi',
    description:
      'Live cryptocurrency prices, market caps, 24h volume, and market trends across thousands of tokens.',
    author: 'CoinGecko',
    homepage: 'https://coingecko.com',
    base_url: 'https://api.coingecko.com/api/v3',
    auth_type: 'none',
  },
  {
    id: 'hackernews',
    name: 'HackerNews Reader',
    category: 'Tech & News',
    kind: 'openapi',
    description:
      'Official Firebase HackerNews API for top stories, new items, and developer discussions.',
    author: 'Y Combinator',
    homepage: 'https://news.ycombinator.com',
    base_url: 'https://hacker-news.firebaseio.com/v0',
    auth_type: 'none',
  },
  {
    id: 'github_mcp',
    name: 'GitHub MCP Server',
    category: 'Developer Tools',
    kind: 'mcp_stdio',
    description:
      'Model Context Protocol server for inspecting repositories, issues, commits, and pull requests.',
    author: 'Model Context Protocol',
    homepage: 'https://github.com/modelcontextprotocol/servers',
    command: 'npx',
    args: ['-y', '@modelcontextprotocol/server-github'],
    auth_type: 'api_key',
    auth_hint: 'Set GITHUB_PERSONAL_ACCESS_TOKEN in env',
  },
  {
    id: 'sqlite_mcp',
    name: 'SQLite MCP Explorer',
    category: 'Databases',
    kind: 'mcp_stdio',
    description:
      'Directly execute read-only queries and inspect schema on local SQLite database files.',
    author: 'Model Context Protocol',
    homepage: 'https://github.com/modelcontextprotocol/servers',
    command: 'uvx',
    args: ['mcp-server-sqlite', '--db-path', 'data/makima.db'],
    auth_type: 'none',
  },
  {
    id: 'fetch_mcp',
    name: 'Web Fetch & Markdown MCP',
    category: 'Web & Search',
    kind: 'mcp_stdio',
    description:
      'Fetches web pages and converts HTML to clean markdown for agent reasoning.',
    author: 'Model Context Protocol',
    homepage: 'https://github.com/modelcontextprotocol/servers',
    command: 'uvx',
    args: ['mcp-server-fetch'],
    auth_type: 'none',
  },
];

export function PluginsModal({ isOpen, onClose, onToolsUpdated }: Props) {
  const [activeTab, setActiveTab] = useState<Tab>('connect');
  const [installed, setInstalled] = useState<PluginItem[]>([]);
  const [catalog, setCatalog] = useState<PluginCatalogItem[]>(FALLBACK_CATALOG);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [successMsg, setSuccessMsg] = useState('');

  // Tab 1: Discovery & Connect
  const [targetUrl, setTargetUrl] = useState('');
  const [discovering, setDiscovering] = useState(false);
  const [discoveryResult, setDiscoveryResult] = useState<DiscoveryResult | null>(null);
  const [authType, setAuthType] = useState<'none' | 'bearer' | 'api_key'>('none');
  const [tokenInput, setTokenInput] = useState('');
  const [headerNameInput, setHeaderNameInput] = useState('Authorization');
  const [showToken, setShowToken] = useState(false);
  const [connecting, setConnecting] = useState(false);

  // Tab 2: Config & Uninstall Confirm for Installed
  const [configuringPluginId, setConfiguringPluginId] = useState<string | null>(null);
  const [confirmUninstallId, setConfirmUninstallId] = useState<string | null>(null);
  const [editToken, setEditToken] = useState('');
  const [editHeaderName, setEditHeaderName] = useState('');
  const [customHeaders, setCustomHeaders] = useState<Record<string, string>>({});
  const [savingKey, setSavingKey] = useState(false);

  // Tab 3: Marketplace
  const [installingCatalogId, setInstallingCatalogId] = useState<string | null>(null);
  const [marketSearch, setMarketSearch] = useState('');
  const [registryUrl, setRegistryUrl] = useState(
    () => localStorage.getItem('makima_marketplace_registry_url') || '',
  );
  const [registryInput, setRegistryInput] = useState(
    () => localStorage.getItem('makima_marketplace_registry_url') || '',
  );
  const [showCustomRegistry, setShowCustomRegistry] = useState(false);

  // Tab 4: Claude Config Import
  const [claudeJsonInput, setClaudeJsonInput] = useState(`{
  "mcpServers": {
    "sqlite": {
      "command": "uvx",
      "args": ["mcp-server-sqlite", "--db-path", "data/makima.db"]
    },
    "fetch": {
      "command": "uvx",
      "args": ["mcp-server-fetch"]
    }
  }
}`);
  const [importingClaude, setImportingClaude] = useState(false);

  const dialogRef = useRef<HTMLDivElement>(null);
  const closeRef = useRef(onClose);
  useEffect(() => {
    closeRef.current = onClose;
  }, [onClose]);

  const loadData = useCallback(
    async (overrideRegistryUrl?: string) => {
      setLoading(true);
      setError('');
      const activeRegistry = overrideRegistryUrl !== undefined ? overrideRegistryUrl : registryUrl;
      try {
        const pluginsPromise = api.plugins().catch(() => ({ plugins: [] }));
        const catalogPromise = activeRegistry
          ? api.pluginCatalog(activeRegistry)
          : api.pluginCatalog().catch(() => ({ catalog: FALLBACK_CATALOG }));

        const [pluginsRes, catalogRes] = await Promise.all([pluginsPromise, catalogPromise]);
        setInstalled(pluginsRes.plugins || []);
        if (catalogRes.catalog && catalogRes.catalog.length > 0) {
          setCatalog(catalogRes.catalog);
        } else if (!activeRegistry) {
          setCatalog(FALLBACK_CATALOG);
        } else {
          setCatalog([]);
          setError(`Custom registry at "${activeRegistry}" returned 0 plugins.`);
        }
      } catch (err) {
        setError(userFacingError(err, 'Failed to load plugins.'));
        if (!activeRegistry) {
          setCatalog((prev) => (prev.length > 0 ? prev : FALLBACK_CATALOG));
        } else {
          setCatalog([]);
        }
      } finally {
        setLoading(false);
      }
    },
    [registryUrl],
  );

  useEffect(() => {
    if (!isOpen) return undefined;
    void loadData();
    const prevFocus = document.activeElement as HTMLElement | null;
    const dialog = dialogRef.current;
    if (!dialog) return undefined;

    const focusable = () =>
      Array.from(
        dialog.querySelectorAll<HTMLElement>(
          'button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), a[href], [tabindex]:not([tabindex="-1"])',
        ),
      );
    const focusTimer = window.setTimeout(() => focusable()[0]?.focus(), 10);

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
      window.clearTimeout(focusTimer);
      dialog.removeEventListener('keydown', handleKeyDown);
      prevFocus?.focus?.();
    };
  }, [isOpen, loadData]);

  if (!isOpen) return null;

  const handleApplyRegistry = async (url: string) => {
    const trimmed = url.trim();
    setRegistryUrl(trimmed);
    setRegistryInput(trimmed);
    if (trimmed) {
      localStorage.setItem('makima_marketplace_registry_url', trimmed);
      setSuccessMsg(`Marketplace connected to custom registry: ${trimmed}`);
    } else {
      localStorage.removeItem('makima_marketplace_registry_url');
      setShowCustomRegistry(false);
      setSuccessMsg('Marketplace reset to curated Makima registry.');
    }
    await loadData(trimmed);
  };

  const handleDiscover = async () => {
    if (!targetUrl.trim()) return;
    setDiscovering(true);
    setError('');
    setSuccessMsg('');
    setDiscoveryResult(null);
    try {
      const res = await api.discoverPlugin(targetUrl.trim());
      if (!res.ok) {
        setError(res.error || 'Could not find OpenAPI spec or plugin manifest on this domain.');
      } else {
        setDiscoveryResult(res);
        if (res.auth_type === 'bearer' || res.auth_type === 'api_key') {
          setAuthType(res.auth_type);
        } else {
          setAuthType('none');
        }
        if (res.auth_header_name) {
          setHeaderNameInput(res.auth_header_name);
        }
      }
    } catch (err) {
      setError(userFacingError(err, 'Auto-discovery probe failed.'));
    } finally {
      setDiscovering(false);
    }
  };

  const handleConnectDiscovered = async () => {
    if (!discoveryResult) return;
    setConnecting(true);
    setError('');
    try {
      const usedHeader = authType === 'api_key' ? headerNameInput.trim() || undefined : undefined;
      const res = await api.installPlugin({
        name: discoveryResult.name || 'Connected API',
        kind: 'openapi',
        description: discoveryResult.description,
        icon: discoveryResult.icon,
        spec_url: discoveryResult.spec_url,
        spec_raw: discoveryResult.spec_raw,
        base_url: discoveryResult.base_url,
        auth_type: authType,
        token: tokenInput.trim() || undefined,
        header_name: usedHeader,
      });
      if (usedHeader && res.plugin?.id) {
        setCustomHeaders((prev) => ({ ...prev, [res.plugin.id]: usedHeader }));
      }
      setSuccessMsg(`Connected ${discoveryResult.name}. AI tools are now active.`);
      setDiscoveryResult(null);
      setTargetUrl('');
      setTokenInput('');
      setHeaderNameInput('Authorization');
      await loadData();
      if (onToolsUpdated) await onToolsUpdated();
      setActiveTab('installed');
    } catch (err) {
      setError(userFacingError(err, 'Failed to activate plugin.'));
    } finally {
      setConnecting(false);
    }
  };

  const handleToggle = async (plugin: PluginItem) => {
    try {
      const nextEnabled = !plugin.enabled;
      const res = await api.togglePlugin(plugin.id, nextEnabled);
      setInstalled((prev) =>
        prev.map((p) =>
          p.id === plugin.id
            ? { ...p, enabled: nextEnabled, trusted: res.plugin?.trusted ?? (nextEnabled ? true : p.trusted) }
            : p,
        ),
      );
      if (onToolsUpdated) await onToolsUpdated();
    } catch (err) {
      setError(userFacingError(err, 'Could not toggle plugin.'));
    }
  };

  const handleUninstall = async (pluginId: string) => {
    try {
      await api.uninstallPlugin(pluginId);
      setInstalled((prev) => prev.filter((p) => p.id !== pluginId));
      setConfirmUninstallId(null);
      setSuccessMsg('Extension uninstalled.');
      if (onToolsUpdated) await onToolsUpdated();
    } catch (err) {
      setError(userFacingError(err, 'Could not uninstall plugin.'));
    }
  };

  const handleSaveKey = async (pluginId: string) => {
    setSavingKey(true);
    setError('');
    try {
      const plugin = installed.find((p) => p.id === pluginId) as
        | (PluginItem & { header_name?: string })
        | undefined;
      const existingPluginHeader = plugin?.header_name || customHeaders[pluginId] || '';
      const resolvedHeader = editHeaderName.trim() || existingPluginHeader || 'Authorization';
      await api.configurePlugin(pluginId, editToken.trim(), resolvedHeader);
      setCustomHeaders((prev) => ({ ...prev, [pluginId]: resolvedHeader }));
      setConfiguringPluginId(null);
      setEditToken('');
      setEditHeaderName('');
      setSuccessMsg('API credentials updated.');
      await loadData();
    } catch (err) {
      setError(userFacingError(err, 'Failed to save credentials.'));
    } finally {
      setSavingKey(false);
    }
  };

  const handleInstallCatalog = async (item: PluginCatalogItem) => {
    setInstallingCatalogId(item.id);
    setError('');
    try {
      await api.installPlugin(item as Record<string, unknown>);
      setSuccessMsg(`Installed ${item.name}.`);
      await loadData();
      if (onToolsUpdated) await onToolsUpdated();
    } catch (err) {
      setError(userFacingError(err, `Failed to install ${item.name}.`));
    } finally {
      setInstallingCatalogId(null);
    }
  };

  const handleImportClaude = async () => {
    setImportingClaude(true);
    setError('');
    try {
      const parsed = JSON.parse(claudeJsonInput);
      const res = await api.importClaudeConfig(parsed);
      setSuccessMsg(res.message || 'Imported MCP servers.');
      await loadData();
      if (onToolsUpdated) await onToolsUpdated();
      setActiveTab('installed');
    } catch (err) {
      setError(userFacingError(err, 'Invalid JSON or import error.'));
    } finally {
      setImportingClaude(false);
    }
  };

  const filteredCatalog = catalog.filter((item) => {
    if (!item) return false;
    const q = marketSearch.trim().toLowerCase();
    if (!q) return true;
    return (
      String(item.name || '').toLowerCase().includes(q) ||
      String(item.category || '').toLowerCase().includes(q) ||
      String(item.description || '').toLowerCase().includes(q)
    );
  });

  return (
    <div
      className="mk-modal-backdrop"
      onMouseDown={(e) => e.target === e.currentTarget && onClose()}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="makima-plugins-title"
        className="mk-modal mk-plugins-dialog"
      >
        <div className="mk-modal-head">
          <div className="mk-modal-head-copy">
            <span className="mk-modal-kicker">OpenAPI &amp; Model Context Protocol</span>
            <h2 id="makima-plugins-title">Extensions Hub</h2>
          </div>
          <div className="mk-modal-head-actions">
            <span className="mk-chip-mini accent">{installed.length} installed</span>
            <Button onClick={onClose} aria-label="Close extensions hub" title="Close extensions">
              <X size={16} aria-hidden="true" />
            </Button>
          </div>
        </div>

        <nav className="mk-modal-tabs" role="tablist" aria-label="Extension hub sections">
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === 'connect'}
            className={`mk-modal-tab ${activeTab === 'connect' ? 'is-active' : ''}`}
            onClick={() => setActiveTab('connect')}
          >
            <Globe size={15} aria-hidden="true" />
            <span>Connect OpenAPI</span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === 'installed'}
            className={`mk-modal-tab ${activeTab === 'installed' ? 'is-active' : ''}`}
            onClick={() => setActiveTab('installed')}
          >
            <Wrench size={15} aria-hidden="true" />
            <span>Installed</span>
            <span className="mk-tab-count">{installed.length}</span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === 'marketplace'}
            className={`mk-modal-tab ${activeTab === 'marketplace' ? 'is-active' : ''}`}
            onClick={() => {
              setActiveTab('marketplace');
              if (catalog.length === 0) void loadData();
            }}
          >
            <Store size={15} aria-hidden="true" />
            <span>Marketplace</span>
            <span className="mk-tab-count">{catalog.length}</span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === 'claude'}
            className={`mk-modal-tab ${activeTab === 'claude' ? 'is-active' : ''}`}
            onClick={() => setActiveTab('claude')}
          >
            <Terminal size={15} aria-hidden="true" />
            <span>Import MCP JSON</span>
          </button>
        </nav>

        {error && (
          <div className="mk-modal-alert" role="alert">
            <div className="mk-inline-error">
              <AlertCircle size={15} aria-hidden="true" />
              <span>{error}</span>
            </div>
          </div>
        )}
        {successMsg && (
          <div className="mk-modal-alert" role="status">
            <div className="mk-inline-success">
              <CheckCircle2 size={15} aria-hidden="true" />
              <span>{successMsg}</span>
            </div>
          </div>
        )}

        <div className="mk-modal-body">
          {activeTab === 'connect' && (
            <div className="mk-plugin-stack">
              <div className="mk-plugin-card">
                <h3>Connect Website or REST API</h3>
                <p className="mk-muted-copy">
                  Enter any API domain (for example <code>api.weather.gov</code>) or direct OpenAPI
                  3.0 JSON URL. Makima probes manifests and registers callable tools automatically.
                </p>

                <div className="mk-inline-form">
                  <input
                    type="text"
                    placeholder="api.weather.gov or https://petstore.swagger.io/v2/swagger.json"
                    value={targetUrl}
                    onChange={(e) => setTargetUrl(e.target.value)}
                    onKeyDown={(e) => e.key === 'Enter' && void handleDiscover()}
                    aria-label="Target domain or OpenAPI URL"
                  />
                  <Button
                    className="is-primary"
                    onClick={() => void handleDiscover()}
                    disabled={discovering || !targetUrl.trim()}
                  >
                    {discovering ? (
                      <Loader2 size={14} className="mk-spin" aria-hidden="true" />
                    ) : (
                      <Search size={14} aria-hidden="true" />
                    )}
                    <span>Discover</span>
                  </Button>
                </div>

                <div className="mk-preset-links">
                  <span className="mk-mono-meta">Quick presets:</span>
                  <button
                    type="button"
                    className="mk-link-btn"
                    onClick={() => setTargetUrl('api.weather.gov')}
                  >
                    Weather.gov
                  </button>
                  <button
                    type="button"
                    className="mk-link-btn"
                    onClick={() => setTargetUrl('https://petstore.swagger.io/v2/swagger.json')}
                  >
                    Swagger Petstore
                  </button>
                  <button
                    type="button"
                    className="mk-link-btn"
                    onClick={() => setTargetUrl('https://api.github.com')}
                  >
                    GitHub REST
                  </button>
                </div>
              </div>

              {discoveryResult && (
                <div className="mk-plugin-card mk-discovery-card">
                  <div className="mk-plugin-row-head">
                    <div className="mk-plugin-identity">
                      <PluginLogo
                        id={discoveryResult.name}
                        kind={discoveryResult.plugin_type}
                        icon={discoveryResult.icon}
                        baseUrl={discoveryResult.base_url}
                        name={discoveryResult.name}
                      />
                      <div>
                        <div className="mk-list-title">
                          <strong>{discoveryResult.name}</strong>
                          <span className="mk-chip-mini accent">
                            {discoveryResult.plugin_type === 'chatgpt_plugin'
                              ? 'ChatGPT Plugin'
                              : 'OpenAPI 3.0'}
                          </span>
                        </div>
                        <small>{discoveryResult.description || 'No description provided.'}</small>
                      </div>
                    </div>
                    <span className="mk-chip-mini mono">
                      {discoveryResult.endpoints_count} endpoints
                    </span>
                  </div>

                  {discoveryResult.endpoints.length > 0 && (
                    <div className="mk-endpoint-wrap">
                      <span className="mk-mono-meta">Detected operations:</span>
                      <div className="mk-endpoint-list">
                        {discoveryResult.endpoints.slice(0, 15).map((ep, idx) => (
                          <span key={idx} className="mk-endpoint-pill">
                            <strong>{ep.method}</strong>
                            <span>{ep.path}</span>
                          </span>
                        ))}
                        {discoveryResult.endpoints.length > 15 && (
                          <span className="mk-mono-meta">
                            +{discoveryResult.endpoints.length - 15} more
                          </span>
                        )}
                      </div>
                    </div>
                  )}

                  <div className="mk-auth-config">
                    <div className="mk-list-title">
                      <Key size={13} className="mk-accent-icon" aria-hidden="true" />
                      <strong>Authentication method</strong>
                    </div>

                    <div className="mk-radio-row">
                      <label className="mk-radio-label">
                        <input
                          type="radio"
                          name="pluginAuthType"
                          value="none"
                          checked={authType === 'none'}
                          onChange={() => setAuthType('none')}
                        />
                        <span>None (Public API)</span>
                      </label>
                      <label className="mk-radio-label">
                        <input
                          type="radio"
                          name="pluginAuthType"
                          value="bearer"
                          checked={authType === 'bearer'}
                          onChange={() => setAuthType('bearer')}
                        />
                        <span>Bearer Token</span>
                      </label>
                      <label className="mk-radio-label">
                        <input
                          type="radio"
                          name="pluginAuthType"
                          value="api_key"
                          checked={authType === 'api_key'}
                          onChange={() => setAuthType('api_key')}
                        />
                        <span>API Key Header</span>
                      </label>
                    </div>

                    {authType !== 'none' && (
                      <div className="mk-form-grid">
                        {authType === 'api_key' && (
                          <label className="mk-field">
                            <span>Header Name</span>
                            <input
                              type="text"
                              value={headerNameInput}
                              onChange={(e) => setHeaderNameInput(e.target.value)}
                              placeholder="X-API-KEY or Authorization"
                            />
                          </label>
                        )}
                        <label className="mk-field">
                          <span>Token or Secret Key</span>
                          <div className="mk-secret-input">
                            <input
                              type={showToken ? 'text' : 'password'}
                              value={tokenInput}
                              onChange={(e) => setTokenInput(e.target.value)}
                              placeholder="Enter API key or access token"
                            />
                            <Button
                              onClick={() => setShowToken((prev) => !prev)}
                              aria-label={showToken ? 'Hide token' : 'Show token'}
                            >
                              {showToken ? (
                                <EyeOff size={14} aria-hidden="true" />
                              ) : (
                                <Eye size={14} aria-hidden="true" />
                              )}
                            </Button>
                          </div>
                        </label>
                      </div>
                    )}
                  </div>

                  <div className="mk-card-footer-end">
                    <Button
                      className="is-good"
                      onClick={() => void handleConnectDiscovered()}
                      disabled={connecting}
                    >
                      {connecting ? (
                        <Loader2 size={14} className="mk-spin" aria-hidden="true" />
                      ) : (
                        <Zap size={14} aria-hidden="true" />
                      )}
                      <span>Connect &amp; Activate Tools</span>
                    </Button>
                  </div>
                </div>
              )}
            </div>
          )}

          {activeTab === 'installed' && (
            <div className="mk-plugin-stack">
              {installed.length === 0 ? (
                <EmptyState
                  text="No custom extensions installed yet. Connect an OpenAPI URL or browse the Marketplace."
                  action={
                    <Button className="is-primary" onClick={() => setActiveTab('marketplace')}>
                      <span>Browse Marketplace</span>
                    </Button>
                  }
                />
              ) : (
                installed.map((plugin) => {
                  const pluginHeaderName =
                    (plugin as PluginItem & { header_name?: string }).header_name ||
                    customHeaders[plugin.id] ||
                    '';
                  return (
                  <div className="mk-plugin-card" key={plugin.id}>
                    <div className="mk-plugin-row-head">
                      <div className="mk-plugin-identity">
                        <PluginLogo
                          id={plugin.id}
                          kind={plugin.kind}
                          icon={plugin.icon}
                          homepage={plugin.homepage}
                          baseUrl={plugin.base_url}
                          name={plugin.name}
                        />
                        <div className="mk-list-copy">
                          <div className="mk-list-title">
                            <strong>{plugin.name}</strong>
                            <span className="mk-chip-mini mono">{plugin.kind}</span>
                            {!plugin.trusted && (
                              <span className="mk-chip-status warn">Pending Approval</span>
                            )}
                            {plugin.auth_type !== 'none' && (
                              <span
                                className={`mk-chip-status ${plugin.auth_configured ? 'good' : 'warn'}`}
                              >
                                {plugin.auth_configured ? 'Key Configured' : 'Needs Key'}
                              </span>
                            )}
                          </div>
                          <small>{plugin.description || 'No description provided.'}</small>
                          <div className="mk-mono-meta">
                            {plugin.tools_count} tools active
                            {plugin.base_url ? ` · ${plugin.base_url}` : ''}
                            {pluginHeaderName ? ` · Header: ${pluginHeaderName}` : ''}
                          </div>
                        </div>
                      </div>

                      <div className="mk-list-actions">
                        <Toggle
                          checked={plugin.enabled}
                          onChange={() => void handleToggle(plugin)}
                          label={`Enable ${plugin.name}`}
                        />
                        <Button
                          onClick={() => {
                            const nextId = configuringPluginId === plugin.id ? null : plugin.id;
                            setConfiguringPluginId(nextId);
                            setEditToken('');
                            setEditHeaderName(nextId ? pluginHeaderName : '');
                          }}
                          title="Configure credentials"
                          aria-label={`Configure credentials for ${plugin.name}`}
                        >
                          <Key size={14} aria-hidden="true" />
                        </Button>
                        {confirmUninstallId === plugin.id ? (
                          <div className="mk-inline-confirm">
                            <Button
                              className="is-danger"
                              onClick={() => void handleUninstall(plugin.id)}
                            >
                              <span>Remove</span>
                            </Button>
                            <Button onClick={() => setConfirmUninstallId(null)}>Cancel</Button>
                          </div>
                        ) : (
                          <Button
                            className="is-danger"
                            onClick={() => setConfirmUninstallId(plugin.id)}
                            title="Uninstall plugin"
                            aria-label={`Uninstall ${plugin.name}`}
                          >
                            <Trash2 size={14} aria-hidden="true" />
                          </Button>
                        )}
                      </div>
                    </div>

                    {configuringPluginId === plugin.id && (
                      <div className="mk-inline-form">
                        {(plugin.auth_type === 'api_key' || Boolean(pluginHeaderName)) && (
                          <input
                            type="text"
                            placeholder="Header Name (e.g. X-API-Key)"
                            aria-label={`Auth header name for ${plugin.name}`}
                            value={editHeaderName}
                            onChange={(e) => setEditHeaderName(e.target.value)}
                          />
                        )}
                        <input
                          type="password"
                          placeholder="New API Key or Token"
                          aria-label={`New API key for ${plugin.name}`}
                          value={editToken}
                          onChange={(e) => setEditToken(e.target.value)}
                        />
                        <Button
                          className="is-primary"
                          onClick={() => void handleSaveKey(plugin.id)}
                          disabled={
                            savingKey ||
                            (!editToken.trim() && !(plugin.auth_configured && editHeaderName.trim()))
                          }
                        >
                          {savingKey ? (
                            <Loader2 size={13} className="mk-spin" aria-hidden="true" />
                          ) : (
                            <Check size={13} aria-hidden="true" />
                          )}
                          <span>Save Key</span>
                        </Button>
                      </div>
                    )}
                  </div>
                  );
                })
              )}
            </div>
          )}

          {activeTab === 'marketplace' && (
            <ErrorBoundary name="Marketplace Tab">
              <div className="mk-plugin-stack">
                <div className="mk-plugin-card">
                  <div className="mk-plugin-row-head">
                    <div className="mk-list-title">
                      <Store size={15} className="mk-accent-icon" aria-hidden="true" />
                      <strong>Marketplace source</strong>
                      <span className="mk-chip-mini mono">
                        {registryUrl || 'Official Curated Feed'}
                      </span>
                    </div>
                    <div className="mk-list-actions">
                      <Button
                        className={!registryUrl ? 'is-primary' : ''}
                        onClick={() => void handleApplyRegistry('')}
                      >
                        Official Store
                      </Button>
                      <Button
                        className={registryUrl || showCustomRegistry ? 'is-active' : ''}
                        onClick={() => setShowCustomRegistry(true)}
                      >
                        Custom URL
                      </Button>
                    </div>
                  </div>

                  {(showCustomRegistry || registryUrl) && (
                    <div className="mk-plugin-stack-sm">
                      <div className="mk-inline-form">
                        <input
                          type="text"
                          placeholder="https://registry.modelcontextprotocol.io/v0/servers"
                          value={registryInput}
                          onChange={(e) => setRegistryInput(e.target.value)}
                          onKeyDown={(e) =>
                            e.key === 'Enter' && void handleApplyRegistry(registryInput)
                          }
                          aria-label="Custom marketplace registry URL"
                        />
                        <Button
                          className="is-primary"
                          onClick={() => void handleApplyRegistry(registryInput)}
                          disabled={loading || !registryInput.trim()}
                        >
                          {loading ? (
                            <Loader2 size={13} className="mk-spin" aria-hidden="true" />
                          ) : (
                            <span>Connect</span>
                          )}
                        </Button>
                        {registryUrl && (
                          <Button
                            onClick={() => {
                              setShowCustomRegistry(false);
                              void handleApplyRegistry('');
                            }}
                          >
                            Reset
                          </Button>
                        )}
                      </div>

                      <div className="mk-preset-links">
                        <span className="mk-mono-meta">Preset:</span>
                        <button
                          type="button"
                          className="mk-link-btn"
                          onClick={() => {
                            const url = 'https://registry.modelcontextprotocol.io/v0/servers';
                            setRegistryInput(url);
                            void handleApplyRegistry(url);
                          }}
                        >
                          Official MCP Global Registry
                        </button>
                      </div>
                    </div>
                  )}
                </div>

                <div className="mk-workspace-toolbar">
                  <Search size={14} className="mk-muted-icon shrink-0" aria-hidden="true" />
                  <input
                    type="text"
                    placeholder="Search marketplace extensions..."
                    value={marketSearch}
                    onChange={(e) => setMarketSearch(e.target.value)}
                    aria-label="Search marketplace"
                  />
                  {marketSearch && (
                    <Button
                      onClick={() => setMarketSearch('')}
                      aria-label="Clear marketplace search"
                    >
                      <X size={13} aria-hidden="true" />
                    </Button>
                  )}
                  <Button onClick={() => void loadData()} disabled={loading}>
                    <RefreshCw
                      size={13}
                      className={loading ? 'mk-spin' : ''}
                      aria-hidden="true"
                    />
                    <span>Refresh</span>
                  </Button>
                </div>

                {loading && catalog.length === 0 ? (
                  <EmptyState text="Loading curated marketplace extensions..." />
                ) : filteredCatalog.length === 0 ? (
                  <EmptyState
                    text={
                      catalog.length === 0
                        ? 'No marketplace extensions available.'
                        : `No tools match "${marketSearch}".`
                    }
                    action={
                      <Button
                        onClick={() =>
                          catalog.length === 0 ? void loadData() : setMarketSearch('')
                        }
                      >
                        <span>{catalog.length === 0 ? 'Retry' : 'Clear search'}</span>
                      </Button>
                    }
                  />
                ) : (
                  <div className="mk-catalog-grid">
                    {filteredCatalog.map((item, idx) => {
                      const itemName = String(item.name || 'Extension');
                      const itemCategory = String(item.category || 'Community');
                      const itemDesc = String(item.description || '');
                      const safeHref = safeExternalUrl(getDisplayUrl(item.homepage || item.base_url));
                      const isInstalled = installed.some(
                        (p) => (item.id && p.id === item.id) || (itemName && p.name === itemName),
                      );
                      const uniqueKey = item.id || `${itemName}-${idx}`;

                      return (
                        <article className="mk-catalog-card" key={uniqueKey}>
                          <div className="mk-plugin-row-head">
                            <PluginLogo
                              id={item.id || itemName}
                              kind={item.kind}
                              category={itemCategory}
                              icon={item.icon}
                              homepage={item.homepage}
                              baseUrl={item.base_url}
                              name={itemName}
                            />
                            <span className="mk-chip-mini">{itemCategory}</span>
                          </div>
                          <h4>{itemName}</h4>
                          <p className="mk-muted-copy">{itemDesc}</p>
                          {safeHref && (
                            <a
                              href={safeHref}
                              target="_blank"
                              rel="noopener noreferrer"
                              className="mk-catalog-link"
                            >
                              <span>{safeHref.replace(/^https?:\/\//, '')}</span>
                              <ExternalLink size={11} aria-hidden="true" />
                            </a>
                          )}
                          <footer className="mk-catalog-foot">
                            <span className="mk-mono-meta">
                              {item.auth_type === 'none' ? 'No API key' : 'Requires key'}
                            </span>
                            {isInstalled ? (
                              <span className="mk-chip-status good">
                                <Check size={12} aria-hidden="true" />
                                <span>Installed</span>
                              </span>
                            ) : (
                              <Button
                                className="is-primary"
                                onClick={() => void handleInstallCatalog(item)}
                                disabled={installingCatalogId === item.id}
                              >
                                {installingCatalogId === item.id ? (
                                  <Loader2 size={13} className="mk-spin" aria-hidden="true" />
                                ) : (
                                  <Plus size={13} aria-hidden="true" />
                                )}
                                <span>Install</span>
                              </Button>
                            )}
                          </footer>
                        </article>
                      );
                    })}
                  </div>
                )}
              </div>
            </ErrorBoundary>
          )}

          {activeTab === 'claude' && (
            <div className="mk-plugin-stack">
              <div className="mk-plugin-card">
                <h3>Import Claude Desktop Configuration</h3>
                <p className="mk-muted-copy">
                  Paste your <code>claude_desktop_config.json</code> payload below. Imported MCP
                  servers are staged safely until you enable and approve them in the Installed tab.
                </p>
              </div>

              <label className="mk-field mk-field-full">
                <span>MCP JSON configuration</span>
                <textarea
                  rows={11}
                  className="mk-code-textarea"
                  value={claudeJsonInput}
                  onChange={(e) => setClaudeJsonInput(e.target.value)}
                />
              </label>

              <div className="mk-card-footer-end">
                <Button
                  className="is-primary"
                  onClick={() => void handleImportClaude()}
                  disabled={importingClaude || !claudeJsonInput.trim()}
                >
                  {importingClaude ? (
                    <Loader2 size={14} className="mk-spin" aria-hidden="true" />
                  ) : (
                    <Layers size={14} aria-hidden="true" />
                  )}
                  <span>Import MCP Servers</span>
                </Button>
              </div>
            </div>
          )}
        </div>

        <div className="mk-modal-foot">
          <span className="mk-mono-meta">
            Credentials stay local on backend (~/.makima/plugins/.secrets.json).
          </span>
          <Button onClick={onClose}>Done</Button>
        </div>
      </div>
    </div>
  );
}

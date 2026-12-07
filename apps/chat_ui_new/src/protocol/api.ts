/**
 * Typed REST client for the Makima backend (makima/api/app.py).
 * All paths are relative; Vite proxies /api and /health to 127.0.0.1:8080 (or MAKIMA_API_PORT) in dev.
 * Unwraps backend JSON envelopes ({ sessions }, { session }, { settings }, { connectors }, { tools }, { plugins }, { catalog }).
 * Spec: UI_SPEC.md section 7.
 */
import { isRecord } from './guards';
import type {
  Connector,
  DiscoveryResult,
  PluginCatalogItem,
  PluginItem,
  Session,
  SessionPatch,
  SessionSummary,
  SystemStatus,
  ToolInfo,
  UiSettings,
  VoiceCapabilities,
} from './types';

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
    public body?: unknown,
  ) {
    super(message);
    this.name = 'ApiError';
  }
}

function formatErrorDetail(parsed: unknown, statusText: string, status: number): string {
  if (isRecord(parsed) && 'detail' in parsed) {
    const detail = parsed.detail;
    if (typeof detail === 'string' && detail.trim()) {
      return detail;
    }
    if (Array.isArray(detail)) {
      const parts = detail
        .map((item) => {
          if (typeof item === 'string') return item;
          if (isRecord(item)) {
            const msg = typeof item.msg === 'string' ? item.msg : JSON.stringify(item);
            const loc = Array.isArray(item.loc)
              ? item.loc
                  .filter((seg): seg is string | number => typeof seg === 'string' || typeof seg === 'number')
                  .slice(1)
                  .join('.')
              : '';
            return loc ? `${loc}: ${msg}` : msg;
          }
          return String(item);
        })
        .filter(Boolean);
      if (parts.length > 0) return parts.join('; ');
    }
    if (detail !== undefined && detail !== null) {
      return JSON.stringify(detail);
    }
  }
  return statusText || `HTTP ${status}`;
}

async function request<T>(method: string, path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  const res = await fetch(path, {
    method,
    signal,
    headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const text = await res.text();
  let parsed: unknown = undefined;
  if (text) {
    try {
      parsed = JSON.parse(text);
    } catch {
      parsed = text;
    }
  }
  if (!res.ok) {
    throw new ApiError(res.status, formatErrorDetail(parsed, res.statusText, res.status), parsed);
  }
  return parsed as T;
}

function unwrap<T>(payload: unknown, key: string): T {
  if (isRecord(payload) && key in payload) {
    return payload[key] as T;
  }
  return payload as T;
}

const enc = encodeURIComponent;

export interface ConnectorConfigurePayload {
  credential: string;
  bridge_url?: string;
  enabled?: boolean;
}

export const api = {
  health: () => request<{ status: string }>('GET', '/health'),
  status: () => request<SystemStatus>('GET', '/api/status'),
  diagnostics: () => request<Record<string, unknown>>('GET', '/api/diagnostics'),
  telemetry: () => request<Record<string, unknown>>('GET', '/api/telemetry'),

  // Settings: POST validates ranges (unknown theme -> 422). Send only changed keys.
  getSettings: async () => unwrap<UiSettings>(await request<unknown>('GET', '/api/settings'), 'settings'),
  saveSettings: async (patch: Partial<UiSettings>) =>
    unwrap<UiSettings>(await request<unknown>('POST', '/api/settings', patch), 'settings'),
  resetSettings: async () =>
    unwrap<UiSettings>(await request<unknown>('POST', '/api/settings/reset'), 'settings'),

  // Sessions. NOTE: created_at / updated_at are epoch SECONDS.
  listSessions: async () =>
    unwrap<SessionSummary[]>(await request<unknown>('GET', '/api/sessions?include_archived=true'), 'sessions'),
  searchSessions: async (q: string, signal?: AbortSignal) =>
    unwrap<SessionSummary[]>(
      await request<unknown>('GET', `/api/sessions/search?q=${enc(q)}`, undefined, signal),
      'sessions',
    ),
  createSession: async (body: { title?: string; project_id?: string; active_backend?: string } = {}) =>
    unwrap<Session>(await request<unknown>('POST', '/api/sessions', body), 'session'),
  getSession: async (id: string) =>
    unwrap<Session>(await request<unknown>('GET', `/api/sessions/${enc(id)}`), 'session'),
  patchSession: async (id: string, patch: SessionPatch) =>
    unwrap<Session>(await request<unknown>('PATCH', `/api/sessions/${enc(id)}`, patch), 'session'),
  deleteSession: async (id: string): Promise<{ ok: boolean }> => {
    const raw = await request<unknown>('DELETE', `/api/sessions/${enc(id)}`);
    if (isRecord(raw)) {
      return { ok: Boolean(raw.ok ?? raw.deleted) };
    }
    return { ok: true };
  },
  exportSessionUrl: (id: string) => `/api/sessions/${enc(id)}/export`,

  // Connectors
  listConnectors: async () =>
    unwrap<Connector[]>(await request<unknown>('GET', '/api/connectors'), 'connectors'),
  setConnectorEnabled: async (id: string, enabled: boolean) =>
    unwrap<Connector>(await request<unknown>('POST', `/api/connectors/${enc(id)}`, { enabled }), 'connector'),
  checkConnector: async (id: string) =>
    unwrap<Connector>(await request<unknown>('POST', `/api/connectors/${enc(id)}/check`), 'connector'),
  configureConnector: async (id: string, payload: ConnectorConfigurePayload) =>
    unwrap<Connector>(
      await request<unknown>('POST', `/api/connectors/${enc(id)}/configure`, payload),
      'connector',
    ),
  disconnectConnector: async (id: string) =>
    unwrap<Connector>(await request<unknown>('POST', `/api/connectors/${enc(id)}/disconnect`), 'connector'),

  // Tools
  listTools: async () => unwrap<ToolInfo[]>(await request<unknown>('GET', '/api/tools'), 'tools'),
  setToolEnabled: (name: string, enabled: boolean) =>
    request<{ name: string; enabled: boolean; saved?: boolean }>(
      'POST',
      `/api/tools/${enc(name)}/enabled`,
      { enabled },
    ),
  checkTool: (name: string) =>
    request<{ name: string; ok: boolean; enabled: boolean; status: string }>(
      'POST',
      `/api/tools/${enc(name)}/check`,
    ),

  // Plugins
  listPlugins: async () => unwrap<PluginItem[]>(await request<unknown>('GET', '/api/plugins'), 'plugins'),
  pluginCatalog: async () =>
    unwrap<PluginCatalogItem[]>(await request<unknown>('GET', '/api/plugins/catalog'), 'catalog'),
  discoverPlugin: (url: string) => request<DiscoveryResult>('POST', '/api/plugins/discover', { url }),
  installPlugin: async (body: Record<string, unknown>) =>
    unwrap<PluginItem>(await request<unknown>('POST', '/api/plugins/install', body), 'plugin'),
  togglePlugin: async (id: string, enabled: boolean) =>
    unwrap<PluginItem>(
      await request<unknown>('POST', `/api/plugins/${enc(id)}/toggle`, { enabled }),
      'plugin',
    ),
  configurePlugin: async (id: string, body: Record<string, unknown>) =>
    unwrap<PluginItem>(
      await request<unknown>('POST', `/api/plugins/${enc(id)}/configure`, body),
      'plugin',
    ),
  deletePlugin: (id: string) => request<{ ok: boolean }>('DELETE', `/api/plugins/${enc(id)}`),
  syncPlugins: () => request<unknown>('POST', '/api/plugins/sync'),

  // Voice
  voiceCapabilities: () => request<VoiceCapabilities>('GET', '/api/voice/capabilities'),

  // Workspace files (same-origin HTML is served inline: ONLY open in a sandboxed iframe).
  workspaceFileUrl: (path: string) => `/api/workspace/files/${path.split('/').map(enc).join('/')}`,
};

/** Server timestamps are epoch seconds. Convert once, here. */
export const secondsToDate = (s: number): Date => new Date(s * 1000);

/** Resolve the chat WebSocket URL. `ws_url` from settings overrides; otherwise same origin /ws. */
export function resolveWsUrl(override?: string): string {
  if (override && /^wss?:\/\//.test(override)) return override;
  const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
  return `${proto}//${location.host}/ws`;
}

/** Resolve the voice WebSocket URL from `ws_url` override or same origin `/ws/voice`. */
export function resolveVoiceWsUrl(override?: string): string {
  const base = resolveWsUrl(override);
  try {
    const url = new URL(base);
    const cleanPath = url.pathname.replace(/\/+$/, '');
    if (cleanPath.endsWith('/ws/voice')) {
      url.pathname = cleanPath;
    } else if (cleanPath.endsWith('/ws')) {
      url.pathname = `${cleanPath}/voice`;
    } else {
      url.pathname = `${cleanPath}/ws/voice`;
    }
    return url.toString();
  } catch {
    if (/\/ws\/voice\/?$/.test(base)) return base.replace(/\/+$/, '');
    if (/\/ws\/?$/.test(base)) return base.replace(/\/ws\/?$/, '/ws/voice');
    return `${base.replace(/\/+$/, '')}/ws/voice`;
  }
}

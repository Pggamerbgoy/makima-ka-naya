// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { api, ApiError } from '../api';

function jsonResponse(body: unknown, status = 200, statusText = 'OK'): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    statusText,
    text: async () => JSON.stringify(body),
  } as Response;
}

const originalFetch = globalThis.fetch;

afterEach(() => {
  globalThis.fetch = originalFetch;
  vi.restoreAllMocks();
});

describe('protocol/api REST contract & envelope unwrapping', () => {
  it('unwraps backend JSON envelopes for settings, sessions, connectors, tools, and plugins', async () => {
    const fetchMock = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(jsonResponse({ settings: { theme: 'dark', temperature: 0.7 } }))
      .mockResolvedValueOnce(jsonResponse({ settings: { theme: 'light', temperature: 0.5 } }))
      .mockResolvedValueOnce(jsonResponse({ sessions: [{ id: 's1', title: 'One', created_at: 1, updated_at: 2 }] }))
      .mockResolvedValueOnce(jsonResponse({ sessions: [{ id: 's2', title: 'Match', created_at: 3, updated_at: 4 }] }))
      .mockResolvedValueOnce(jsonResponse({ session: { id: 's3', title: 'New', messages: [] } }))
      .mockResolvedValueOnce(jsonResponse({ session: { id: 's3', title: 'New', messages: [] } }))
      .mockResolvedValueOnce(jsonResponse({ session: { id: 's3', title: 'Renamed', pinned: true, messages: [] } }))
      .mockResolvedValueOnce(jsonResponse({ deleted: true, session_id: 's3' }))
      .mockResolvedValueOnce(jsonResponse({ connectors: [{ id: 'github', name: 'GitHub', health: 'ready', enabled: true, category: 'vcs', description: '' }] }))
      .mockResolvedValueOnce(jsonResponse({ connector: { id: 'github', name: 'GitHub', health: 'ready', enabled: true, category: 'vcs', description: '' } }))
      .mockResolvedValueOnce(jsonResponse({ tools: [{ type: 'run_bash', category: 'system', enabled: true, is_destructive: true, live: true }] }))
      .mockResolvedValueOnce(jsonResponse({ plugins: [{ id: 'p1', name: 'Plugin 1', kind: 'openapi', enabled: true, trusted: true, description: '', tools_count: 1, health: 'ready' }] }))
      .mockResolvedValueOnce(jsonResponse({ catalog: [{ id: 'cat-1', name: 'Catalog 1', category: 'dev', kind: 'openapi', description: '', auth_type: 'none' }] }));

    globalThis.fetch = fetchMock;

    const sGet = await api.getSettings();
    expect(sGet.theme).toBe('dark');

    const sSave = await api.saveSettings({ theme: 'light' });
    expect(sSave.theme).toBe('light');
    expect(fetchMock.mock.calls[1]?.[0]).toBe('/api/settings');
    expect(fetchMock.mock.calls[1]?.[1]?.method).toBe('POST');

    const sessions = await api.listSessions();
    expect(fetchMock.mock.calls[2]?.[0]).toBe('/api/sessions?include_archived=true');
    expect(sessions).toHaveLength(1);
    expect(sessions[0]?.id).toBe('s1');

    const searched = await api.searchSessions('a b');
    expect(fetchMock.mock.calls[3]?.[0]).toBe('/api/sessions/search?q=a%20b');
    expect(searched[0]?.id).toBe('s2');

    const created = await api.createSession({ title: 'New', active_backend: 'b1' });
    expect(created.id).toBe('s3');

    const loaded = await api.getSession('s3');
    expect(loaded.id).toBe('s3');

    const patched = await api.patchSession('s3', { pinned: true });
    expect(patched.pinned).toBe(true);

    const deleted = await api.deleteSession('s3');
    expect(deleted.ok).toBe(true);

    const connectors = await api.listConnectors();
    expect(connectors[0]?.id).toBe('github');

    const configured = await api.configureConnector('github', {
      credential: 'tok',
      bridge_url: 'http://localhost:9000',
    });
    expect(configured.id).toBe('github');
    expect(JSON.parse(String(fetchMock.mock.calls[9]?.[1]?.body))).toEqual({
      credential: 'tok',
      bridge_url: 'http://localhost:9000',
    });

    const tools = await api.listTools();
    expect(tools[0]?.type).toBe('run_bash');

    const plugins = await api.listPlugins();
    expect(plugins[0]?.id).toBe('p1');

    const catalog = await api.pluginCatalog();
    expect(catalog[0]?.id).toBe('cat-1');
  });

  it('formats FastAPI 422 Pydantic validation error arrays cleanly', async () => {
    globalThis.fetch = vi.fn<typeof fetch>().mockResolvedValueOnce(
      jsonResponse(
        {
          detail: [
            {
              loc: ['body', 'temperature'],
              msg: 'Input should be less than or equal to 2',
              type: 'less_than_equal',
            },
          ],
        },
        422,
        'Unprocessable Entity',
      ),
    );

    await expect(api.saveSettings({ temperature: 5 })).rejects.toMatchObject({
      status: 422,
      message: 'temperature: Input should be less than or equal to 2',
    });

    try {
      await api.saveSettings({ temperature: 5 });
    } catch (err: unknown) {
      if (err instanceof ApiError) {
        expect(err.message).not.toContain('[object Object]');
      }
    }
  });
});

// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { api } from '../../protocol/api';
import type { SessionSummary } from '../../protocol/types';
import { useSessions } from '../sessions';

vi.mock('../../protocol/api', () => ({
  api: {
    listSessions: vi.fn(),
    searchSessions: vi.fn(),
  },
}));

const session = (id: string): SessionSummary => ({
  id,
  title: id,
  active_backend: '',
  pinned: false,
  archived: false,
  created_at: 1700000000,
  updated_at: 1700000000,
  message_count: 1,
  preview: '',
});

beforeEach(() => {
  useSessions.setState({
    byId: {}, ids: [], loading: false, error: null, searchQuery: '', searching: false,
    searchError: null,
  });
  vi.clearAllMocks();
});

afterEach(() => {
  useSessions.setState({ searchQuery: '', searchError: null, searching: false, loading: false });
});

describe('sessions search ordering', () => {
  it('does not let a slower initial list request overwrite newer search results', async () => {
    let resolveList!: (items: SessionSummary[]) => void;
    vi.mocked(api.listSessions).mockReturnValue(new Promise((resolve) => { resolveList = resolve; }));
    vi.mocked(api.searchSessions).mockResolvedValue([session('match')]);

    const loading = useSessions.getState().loadSessions();
    await useSessions.getState().search('match');
    resolveList([session('stale-list')]);
    await loading;

    expect(useSessions.getState().ids).toEqual(['match']);
    expect(useSessions.getState().loading).toBe(false);
  });

  it('ignores a stale search response even when the API mock ignores abort', async () => {
    let resolveOldSearch!: (items: SessionSummary[]) => void;
    vi.mocked(api.searchSessions)
      .mockReturnValueOnce(new Promise((resolve) => { resolveOldSearch = resolve; }))
      .mockResolvedValueOnce([session('new-match')]);

    const oldSearch = useSessions.getState().search('old');
    await useSessions.getState().search('new');
    resolveOldSearch([session('old-match')]);
    await oldSearch;

    expect(useSessions.getState().ids).toEqual(['new-match']);
    expect(useSessions.getState().searching).toBe(false);
  });
});

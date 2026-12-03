// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { groupSessions } from '../grouping';
import { ThreadRow } from '../ThreadRow';
import { ThreadList } from '../ThreadList';
import { useSessions } from '../../../state/sessions';
import { useUi } from '../../../state/ui';
import { api } from '../../../protocol/api';
import type { SessionSummary } from '../../../protocol/types';
import { secondsToDate } from '../../../lib/time';

vi.mock('../../../protocol/api', () => ({
  api: {
    listSessions: vi.fn(),
    searchSessions: vi.fn(),
    createSession: vi.fn(),
    patchSession: vi.fn(),
    deleteSession: vi.fn(),
    exportSessionUrl: vi.fn((id: string) => `/api/sessions/${id}/export`),
  },
}));

vi.mock('../../../components/toast', () => ({
  toast: {
    show: vi.fn(),
    ok: vi.fn(),
    warn: vi.fn(),
    error: vi.fn(),
  },
}));

afterEach(() => {
  cleanup();
  delete (HTMLElement.prototype as { scrollIntoView?: (options?: ScrollIntoViewOptions) => void })
    .scrollIntoView;
});

describe('ThreadRow', () => {
  it('scrolls the selected conversation into view', () => {
    const scrollIntoView = vi.fn();
    Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', {
      configurable: true,
      value: scrollIntoView,
    });
    const session: SessionSummary = {
      id: 'selected',
      title: 'Selected chat',
      active_backend: '',
      pinned: false,
      archived: false,
      created_at: 1700000000,
      updated_at: 1700000000,
      message_count: 1,
      preview: 'A recent message',
    };

    render(<ThreadRow session={session} isActive onSelect={() => {}} />);

    expect(scrollIntoView).toHaveBeenCalledWith({ block: 'nearest' });
  });

  it('keeps long titles shrinkable beside timestamps and exposes row actions on touch devices', () => {
    const session: SessionSummary = {
      id: 'long-title',
      title: 'A very long conversation title that should never overlap its timestamp',
      active_backend: '',
      pinned: false,
      archived: false,
      created_at: 1700000000,
      updated_at: 1700000000,
      message_count: 1,
      preview: 'A short preview',
    };

    render(<ThreadRow session={session} isActive={false} onSelect={() => {}} />);

    const title = screen.getByText(session.title);
    expect(title.className).toContain('min-w-0 flex-1 truncate');
    expect(title.getAttribute('title')).toBe(session.title);
    expect(title.closest('button')?.className).toContain('pr-24');
    expect(screen.getByRole('button', { name: `Options for ${session.title}` }).className).toContain(
      '[@media(hover:none)]:opacity-100',
    );
  });
});

describe('ThreadList', () => {
  it('collapses older empty conversations while keeping the active empty chat reachable', async () => {
    const now = Math.floor(Date.now() / 1000);
    const sessions: SessionSummary[] = [
      {
        id: 'active-empty',
        title: 'Current draft',
        active_backend: '',
        pinned: false,
        archived: false,
        created_at: now,
        updated_at: now,
        message_count: 0,
        preview: '',
      },
      {
        id: 'old-empty',
        title: 'Unused draft',
        active_backend: '',
        pinned: false,
        archived: false,
        created_at: now - 3600,
        updated_at: now - 3600,
        message_count: 0,
        preview: '',
      },
      {
        id: 'has-messages',
        title: 'Project discussion',
        active_backend: '',
        pinned: false,
        archived: false,
        created_at: now - 7200,
        updated_at: now - 7200,
        message_count: 2,
        preview: 'A saved conversation',
      },
    ];
    vi.mocked(api.listSessions).mockResolvedValue(sessions);
    useSessions.setState({ byId: {}, ids: [], loading: false, error: null, searchQuery: '' });
    useUi.setState({ activeSessionId: 'active-empty' });

    render(<ThreadList />);

    await waitFor(() => expect(screen.getByText('Project discussion')).not.toBeNull());
    expect(screen.getByText('Current draft')).not.toBeNull();
    expect(screen.queryByText('Unused draft')).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: /empty conversations/i }));
    expect(screen.getByText('Unused draft')).not.toBeNull();
  });
});

describe('groupSessions', () => {
  const baseNow = new Date('2024-03-15T12:00:00Z');
  const nowEpoch = Math.floor(baseNow.getTime() / 1000);
  const oneHour = 3600;
  const oneDay = 86400;

  it('correctly partitions sessions into pinned, today, yesterday, week, older, and archived', () => {
    const mockSessions: SessionSummary[] = [
      {
        id: '1',
        title: 'Pinned Chat',
        active_backend: '',
        pinned: true,
        archived: false,
        created_at: nowEpoch - 10 * oneDay,
        updated_at: nowEpoch - 10 * oneDay,
        message_count: 5,
        preview: 'Pinned message',
      },
      {
        id: '2',
        title: 'Today Chat',
        active_backend: '',
        pinned: false,
        archived: false,
        created_at: nowEpoch - oneHour,
        updated_at: nowEpoch - oneHour,
        message_count: 2,
        preview: 'Today message',
      },
      {
        id: '3',
        title: 'Yesterday Chat',
        active_backend: '',
        pinned: false,
        archived: false,
        created_at: nowEpoch - oneDay - oneHour,
        updated_at: nowEpoch - oneDay - oneHour,
        message_count: 1,
        preview: 'Yesterday message',
      },
      {
        id: '4',
        title: 'Week Chat',
        active_backend: '',
        pinned: false,
        archived: false,
        created_at: nowEpoch - 4 * oneDay,
        updated_at: nowEpoch - 4 * oneDay,
        message_count: 3,
        preview: 'Week message',
      },
      {
        id: '5',
        title: 'Older Chat',
        active_backend: '',
        pinned: false,
        archived: false,
        created_at: nowEpoch - 20 * oneDay,
        updated_at: nowEpoch - 20 * oneDay,
        message_count: 8,
        preview: 'Older message',
      },
      {
        id: '6',
        title: 'Archived Chat',
        active_backend: '',
        pinned: false,
        archived: true,
        created_at: nowEpoch - oneHour,
        updated_at: nowEpoch - oneHour,
        message_count: 4,
        preview: 'Archived message',
      },
    ];

    const groups = groupSessions(mockSessions, baseNow);
    const groupKeys = groups.map((g) => g.key);

    expect(groupKeys).toContain('pinned');
    expect(groupKeys).toContain('today');
    expect(groupKeys).toContain('yesterday');
    expect(groupKeys).toContain('week');
    expect(groupKeys).toContain('older');
    expect(groupKeys).toContain('archived');

    expect(groups.find((g) => g.key === 'pinned')?.sessions[0]?.id).toBe('1');
    expect(groups.find((g) => g.key === 'today')?.sessions[0]?.id).toBe('2');
    expect(groups.find((g) => g.key === 'yesterday')?.sessions[0]?.id).toBe('3');
    expect(groups.find((g) => g.key === 'week')?.sessions[0]?.id).toBe('4');
    expect(groups.find((g) => g.key === 'older')?.sessions[0]?.id).toBe('5');
    expect(groups.find((g) => g.key === 'archived')?.sessions[0]?.id).toBe('6');
  });

  it('converts epoch seconds properly and never produces 1970 for 1.7e9 timestamps', () => {
    const timestamp = 1.7e9;
    const date = secondsToDate(timestamp);
    expect(date.getFullYear()).toBeGreaterThanOrEqual(2023);
  });
});

describe('useSessions store', () => {
  beforeEach(() => {
    useSessions.setState({
      byId: {},
      ids: [],
      loading: false,
      error: null,
      searchQuery: '',
      searching: false,
    });
    useUi.setState({ activeSessionId: null });
    vi.clearAllMocks();
  });

  it('loads sessions from api into normalized byId and ids', async () => {
    const mockList: SessionSummary[] = [
      {
        id: 's1',
        title: 'Chat 1',
        active_backend: '',
        pinned: false,
        archived: false,
        created_at: 1700000000,
        updated_at: 1700000000,
        message_count: 2,
        preview: 'Hello',
      },
    ];
    vi.mocked(api.listSessions).mockResolvedValue(mockList);

    await useSessions.getState().loadSessions();

    const state = useSessions.getState();
    expect(state.loading).toBe(false);
    expect(state.ids).toEqual(['s1']);
    expect(state.byId['s1']?.title).toBe('Chat 1');
  });

  it('reuses active session when message_count is 0', async () => {
    const emptySession: SessionSummary = {
      id: 'empty_1',
      title: 'Empty Chat',
      active_backend: '',
      pinned: false,
      archived: false,
      created_at: 1700000000,
      updated_at: 1700000000,
      message_count: 0,
      preview: '',
    };

    useSessions.setState({
      byId: { empty_1: emptySession },
      ids: ['empty_1'],
    });
    useUi.setState({ activeSessionId: 'empty_1' });

    const newId = await useSessions.getState().createSession();

    expect(newId).toBe('empty_1');
    expect(api.createSession).not.toHaveBeenCalled();
  });

  it('optimistically updates patch and rolls back on failure', async () => {
    const session: SessionSummary = {
      id: 's1',
      title: 'Original Title',
      active_backend: '',
      pinned: false,
      archived: false,
      created_at: 1700000000,
      updated_at: 1700000000,
      message_count: 3,
      preview: 'Preview text',
    };

    useSessions.setState({
      byId: { s1: session },
      ids: ['s1'],
    });

    vi.mocked(api.patchSession).mockRejectedValue(new Error('Network error'));

    const success = await useSessions.getState().patchSession('s1', { title: 'New Title' });

    expect(success).toBe(false);
    // Rolled back to original title
    expect(useSessions.getState().byId['s1']?.title).toBe('Original Title');
  });

  it('optimistically deletes session and rolls back on failure', async () => {
    const session: SessionSummary = {
      id: 's1',
      title: 'To Be Deleted',
      active_backend: '',
      pinned: false,
      archived: false,
      created_at: 1700000000,
      updated_at: 1700000000,
      message_count: 1,
      preview: 'Goodbye',
    };

    useSessions.setState({
      byId: { s1: session },
      ids: ['s1'],
    });

    vi.mocked(api.deleteSession).mockRejectedValue(new Error('Delete error'));

    const success = await useSessions.getState().deleteSession('s1');

    expect(success).toBe(false);
    expect(useSessions.getState().ids).toContain('s1');
    expect(useSessions.getState().byId['s1']).toBeDefined();
  });
});

/**
 * Normalized store for conversation sessions.
 * Spec: UI_SPEC.md 5.1, 7.
 * Normalized byId + order, loading/error flags, optimistic updates with rollback.
 */
import { create } from 'zustand';
import { api } from '../protocol/api';
import type { SessionPatch, SessionSummary } from '../protocol/types';
import { toast } from '../components/toast';
import { useUi } from './ui';

export interface SessionsState {
  byId: Record<string, SessionSummary>;
  ids: string[];
  loading: boolean;
  error: string | null;
  searchQuery: string;
  searching: boolean;
  searchError: string | null;

  loadSessions: () => Promise<void>;
  search: (query: string) => Promise<void>;
  createSession: (title?: string) => Promise<string | null>;
  patchSession: (id: string, patch: SessionPatch) => Promise<boolean>;
  deleteSession: (id: string) => Promise<boolean>;
  setSession: (session: SessionSummary) => void;
}

let activeSearchAbortController: AbortController | null = null;
let sessionsLoadSeq = 0;

export const useSessions = create<SessionsState>((set, get) => ({
  byId: {},
  ids: [],
  loading: false,
  error: null,
  searchQuery: '',
  searching: false,
  searchError: null,

  loadSessions: async () => {
    if (activeSearchAbortController) {
      activeSearchAbortController.abort();
      activeSearchAbortController = null;
    }
    const requestSeq = ++sessionsLoadSeq;
    set({ loading: true, error: null, searchError: null, searching: false });
    try {
      const list = await api.listSessions();
      if (requestSeq !== sessionsLoadSeq) return;
      const byId: Record<string, SessionSummary> = {};
      const ids: string[] = [];

      for (const item of list) {
        byId[item.id] = item;
        ids.push(item.id);
      }

      set({ byId, ids, loading: false, error: null });
    } catch (err: unknown) {
      if (requestSeq !== sessionsLoadSeq) return;
      const msg = err instanceof Error ? err.message : 'Failed to load conversations';
      set({ loading: false, error: msg });
    }
  },

  search: async (query: string) => {
    if (activeSearchAbortController) {
      activeSearchAbortController.abort();
      activeSearchAbortController = null;
    }

    const trimmed = query.trim();
    set({ searchQuery: query });

    if (!trimmed) {
      set({ searching: false, searchError: null });
      await get().loadSessions();
      return;
    }

    const requestSeq = ++sessionsLoadSeq;
    set({ searching: true, loading: false, searchError: null, ids: [] });
    const controller = new AbortController();
    activeSearchAbortController = controller;
    set({ searching: true });

    try {
      const results = await api.searchSessions(trimmed, controller.signal);
      if (controller.signal.aborted || requestSeq !== sessionsLoadSeq) return;
      const byId: Record<string, SessionSummary> = { ...get().byId };
      const ids: string[] = [];

      for (const item of results) {
        byId[item.id] = item;
        ids.push(item.id);
      }

      set({ byId, ids, searching: false, searchError: null });
    } catch (err: unknown) {
      if (controller.signal.aborted || requestSeq !== sessionsLoadSeq) return;
      const msg = err instanceof Error ? err.message : 'Search failed';
      toast.error(msg);
      set({ searching: false, searchError: msg });
    }
  },

  createSession: async (title?: string) => {
    const { byId } = get();
    const activeId = useUi.getState().activeSessionId;

    // Reuse active empty session if message_count is 0
    if (activeId && byId[activeId] && byId[activeId].message_count === 0) {
      return activeId;
    }

    try {
      const newSession = await api.createSession(title ? { title } : {});
      const summary: SessionSummary = {
        id: newSession.id,
        title: newSession.title || 'New Chat',
        project_id: newSession.project_id,
        active_backend: newSession.active_backend || '',
        pinned: false,
        archived: false,
        created_at: newSession.created_at,
        updated_at: newSession.updated_at,
        message_count: 0,
        preview: '',
      };

      set((state) => ({
        byId: { ...state.byId, [summary.id]: summary },
        ids: [summary.id, ...state.ids.filter((id) => id !== summary.id)],
      }));

      useUi.getState().setActiveSession(summary.id);
      return summary.id;
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : 'Failed to create new conversation';
      toast.error(msg);
      return null;
    }
  },

  patchSession: async (id: string, patch: SessionPatch) => {
    const current = get().byId[id];
    if (!current) return false;

    // Snapshot for rollback
    const snapshot = { ...current };
    const updated: SessionSummary = { ...current, ...patch };

    // Optimistic update
    set((s) => ({
      byId: { ...s.byId, [id]: updated },
    }));

    try {
      const res = await api.patchSession(id, patch);
      set((s) => {
        const existing = s.byId[id];
        if (!existing) return s;
        return {
          byId: {
            ...s.byId,
            [id]: {
              ...existing,
              title: res.title,
              pinned: res.pinned,
              archived: res.archived,
              updated_at: res.updated_at,
            },
          },
        };
      });
      return true;
    } catch (err: unknown) {
      // Rollback
      set((s) => ({
        byId: { ...s.byId, [id]: snapshot },
      }));
      const msg = err instanceof Error ? err.message : 'Failed to update conversation';
      toast.error(msg);
      return false;
    }
  },

  deleteSession: async (id: string) => {
    const { byId, ids } = get();
    const current = byId[id];
    if (!current) return false;

    // Snapshot for rollback
    const snapshotById = { ...byId };
    const snapshotIds = [...ids];

    // Optimistic removal
    const nextIds = ids.filter((sessionId) => sessionId !== id);
    const nextById = { ...byId };
    delete nextById[id];

    set({ byId: nextById, ids: nextIds });

    // If active session was deleted, select next available or null
    const ui = useUi.getState();
    if (ui.activeSessionId === id) {
      ui.setActiveSession(nextIds[0] ?? null);
    }

    try {
      await api.deleteSession(id);
      toast.ok('Conversation deleted');
      return true;
    } catch (err: unknown) {
      // Rollback
      set({ byId: snapshotById, ids: snapshotIds });
      if (ui.activeSessionId === null) {
        ui.setActiveSession(id);
      }
      const msg = err instanceof Error ? err.message : 'Failed to delete conversation';
      toast.error(msg);
      return false;
    }
  },

  setSession: (session: SessionSummary) => {
    set((s) => ({
      byId: { ...s.byId, [session.id]: session },
      ids: s.ids.includes(session.id) ? s.ids : [session.id, ...s.ids],
    }));
  },
}));

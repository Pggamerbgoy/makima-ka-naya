/**
 * Local UI state only (layout, theme, navigation). Server data lives in feature stores.
 * Persists theme ('nx:theme') and wide-screen panel states ('nx:threadsOpen', 'nx:inspectorOpen').
 */
import { create } from 'zustand';
import type { ConnectionState } from '../protocol/events';
import type { SessionMessage } from '../protocol/types';

export type Theme = 'dark' | 'light';
export type View = 'chat' | 'library' | 'system' | 'extensions' | 'settings';
export type InspectorTab = 'trace' | 'artifacts';

interface UiState {
  theme: Theme;
  view: View;
  threadsOpen: boolean;
  inspectorOpen: boolean;
  inspectorTab: InspectorTab;
  activeSessionId: string | null;
  connection: ConnectionState;
  selectedMessage: SessionMessage | null;

  setTheme: (t: Theme) => void;
  toggleTheme: () => void;
  setView: (v: View) => void;
  toggleThreads: () => void;
  toggleInspector: () => void;
  setInspectorTab: (t: InspectorTab) => void;
  setActiveSession: (id: string | null) => void;
  setConnection: (c: ConnectionState) => void;
  setSelectedMessage: (m: SessionMessage | null) => void;
}

const isWide = () =>
  typeof window !== 'undefined' &&
  typeof window.matchMedia === 'function' &&
  window.matchMedia('(min-width: 1280px)').matches;

function readWidePanelPref(key: string, defaultOpen: boolean): boolean {
  if (!isWide()) return false;
  try {
    const raw = localStorage.getItem(key);
    if (raw === 'true') return true;
    if (raw === 'false') return false;
  } catch {
    /* storage unavailable */
  }
  return defaultOpen;
}

function writeWidePanelPref(key: string, open: boolean) {
  if (!isWide()) return;
  try {
    localStorage.setItem(key, open ? 'true' : 'false');
  } catch {
    /* storage unavailable */
  }
}

function currentTheme(): Theme {
  if (typeof document === 'undefined') return 'dark';
  return document.documentElement.dataset.theme === 'light' ? 'light' : 'dark';
}

function applyTheme(t: Theme) {
  if (typeof document !== 'undefined') {
    document.documentElement.dataset.theme = t;
  }
  try {
    localStorage.setItem('nx:theme', t);
  } catch {
    /* storage unavailable: theme still applies for this session */
  }
}

export const useUi = create<UiState>((set, get) => ({
  theme: currentTheme(),
  view: 'chat',
  threadsOpen: readWidePanelPref('nx:threadsOpen', true),
  inspectorOpen: readWidePanelPref('nx:inspectorOpen', true),
  inspectorTab: 'trace',
  activeSessionId: null,
  connection: 'connecting',
  selectedMessage: null,

  setTheme: (t) => {
    applyTheme(t);
    set({ theme: t });
  },
  toggleTheme: () => get().setTheme(get().theme === 'dark' ? 'light' : 'dark'),
  setView: (view) => set({ view }),
  toggleThreads: () =>
    set((s) => {
      const threadsOpen = !s.threadsOpen;
      writeWidePanelPref('nx:threadsOpen', threadsOpen);
      return isWide()
        ? { threadsOpen }
        : { threadsOpen, inspectorOpen: threadsOpen ? false : s.inspectorOpen };
    }),
  toggleInspector: () =>
    set((s) => {
      const inspectorOpen = !s.inspectorOpen;
      writeWidePanelPref('nx:inspectorOpen', inspectorOpen);
      return isWide()
        ? { inspectorOpen }
        : { inspectorOpen, threadsOpen: inspectorOpen ? false : s.threadsOpen };
    }),
  setInspectorTab: (inspectorTab) => set({ inspectorTab }),
  setActiveSession: (activeSessionId) => set({ activeSessionId, selectedMessage: null }),
  setConnection: (connection) => set({ connection }),
  setSelectedMessage: (selectedMessage) => set({ selectedMessage }),
}));

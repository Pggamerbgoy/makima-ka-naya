import { create } from 'zustand';
import { api, ApiError } from '../protocol/api';
import type { UiSettings } from '../protocol/types';
import { purgeAllDraftStorage } from '../features/chat/composerDrafts';
import { connection } from './connection';
import { useUi } from './ui';
import { toast } from '../components/toast';

export const DEFAULT_SETTINGS: UiSettings = {
  theme: 'dark',
  persona: 'NEURIX AI',
  active_backend: '',
  language: 'auto',
  max_turns: 30,
  temperature: 0.7,
  response_density: 'balanced',
  local_session_persistence: true,
  read_aloud: false,
  wake_word_enabled: false,
  jarvis_mode: false,
  wake_words: ['hey neurix', 'neurix ai', 'jarvis'],
  followup_window_s: 10,
  auto_listen_on_start: false,
  voice_name: '',
  voice_model: '',
  voice_speed: 1.0,
  ws_url: '',
  system_prompt: '',
  thinking_mode: 'auto',
};

interface SettingsStore {
  settings: UiSettings;
  loaded: boolean;
  loading: boolean;
  saving: boolean;
  lastSaved: number | null;
  error: string | null;

  loadSettings: () => Promise<void>;
  updateSettings: (patch: Partial<UiSettings>) => Promise<boolean>;
  resetSettings: () => Promise<boolean>;
}

function valuesEqual(a: unknown, b: unknown): boolean {
  if (Object.is(a, b)) return true;
  if (Array.isArray(a) && Array.isArray(b)) {
    return a.length === b.length && a.every((v, idx) => Object.is(v, b[idx]));
  }
  return false;
}

let latestSaveSeq = 0;

export const useSettings = create<SettingsStore>((set, get) => ({
  settings: DEFAULT_SETTINGS,
  loaded: false,
  loading: false,
  saving: false,
  lastSaved: null,
  error: null,

  loadSettings: async () => {
    if (get().loading || get().loaded) return;
    set({ loading: true, error: null });
    try {
      const serverSettings = await api.getSettings();
      const merged: UiSettings = { ...DEFAULT_SETTINGS, ...serverSettings };
      set({ settings: merged, loaded: true, loading: false, error: null });
      if (!merged.local_session_persistence) {
        purgeAllDraftStorage();
      }
      if (merged.theme) {
        useUi.getState().setTheme(merged.theme);
      }
      if (merged.ws_url && /^wss?:\/\//.test(merged.ws_url)) {
        connection.reconnect(merged.ws_url);
      }
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : 'Failed to load settings from server';
      set({ loading: false, error: msg });
    }
  },

  updateSettings: async (patch: Partial<UiSettings>) => {
    const current = get().settings;
    const changedKeys: Partial<UiSettings> = {};
    for (const [key, value] of Object.entries(patch)) {
      const k = key as keyof UiSettings;
      if (!valuesEqual(current[k], value)) {
        (changedKeys as Record<string, unknown>)[k] = value;
      }
    }

    if (Object.keys(changedKeys).length === 0) {
      return true;
    }

    const saveSeq = ++latestSaveSeq;
    const previous = { ...current };
    const updated = { ...current, ...changedKeys };
    set({ settings: updated, saving: true, error: null });

    if (changedKeys.theme) {
      useUi.getState().setTheme(changedKeys.theme);
    }

    try {
      const saved = await api.saveSettings(changedKeys);
      const mergedSaved: UiSettings = { ...DEFAULT_SETTINGS, ...saved };
      if (!mergedSaved.local_session_persistence) {
        purgeAllDraftStorage();
      }
      if (saveSeq === latestSaveSeq) {
        set({ settings: mergedSaved, loaded: true, saving: false, lastSaved: Date.now(), error: null });
      } else {
        set({ loaded: true, lastSaved: Date.now(), error: null });
      }
      if ('ws_url' in changedKeys) {
        connection.reconnect(mergedSaved.ws_url);
      }
      return true;
    } catch (err: unknown) {
      if (saveSeq === latestSaveSeq) {
        set({ settings: previous, saving: false });
        if (previous.theme) {
          useUi.getState().setTheme(previous.theme);
        }
      } else {
        set({ saving: false });
      }

      let errorMsg = 'Failed to save settings';
      if (err instanceof ApiError && err.status === 422) {
        errorMsg = err.message || 'Validation error: invalid setting value';
      } else if (err instanceof Error) {
        errorMsg = err.message;
      }
      set({ error: errorMsg });
      toast.error(errorMsg);
      return false;
    }
  },

  resetSettings: async () => {
    const saveSeq = ++latestSaveSeq;
    const previous = { ...get().settings };
    set({ saving: true, error: null });

    try {
      const serverReset = await api.resetSettings();
      const merged: UiSettings = { ...DEFAULT_SETTINGS, ...serverReset };
      if (saveSeq === latestSaveSeq) {
        set({ settings: merged, loaded: true, saving: false, lastSaved: Date.now(), error: null });
        if (merged.theme) {
          useUi.getState().setTheme(merged.theme);
        }
        if (!merged.local_session_persistence) {
          purgeAllDraftStorage();
        }
        if (previous.ws_url !== merged.ws_url) {
          connection.reconnect(merged.ws_url);
        }
      } else {
        set({ saving: false });
      }
      return true;
    } catch (err: unknown) {
      const errorMsg = err instanceof Error ? err.message : 'Failed to reset settings';
      set({ saving: false, error: errorMsg });
      toast.error(errorMsg);
      return false;
    }
  },
}));

// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { api, ApiError } from '../../protocol/api';
import { DEFAULT_SETTINGS, useSettings } from '../settings';

vi.mock('../../protocol/api', () => ({
  api: {
    getSettings: vi.fn(),
    saveSettings: vi.fn(),
  },
  resolveWsUrl: vi.fn(() => 'ws://localhost/ws'),
  ApiError: class extends Error {
    constructor(public status: number, message: string) {
      super(message);
      this.name = 'ApiError';
    }
  },
}));

beforeEach(() => {
  vi.clearAllMocks();
  useSettings.setState({
    settings: { ...DEFAULT_SETTINGS },
    loaded: false,
    loading: false,
    saving: false,
    lastSaved: null,
    error: null,
  });
});

describe('settings store', () => {
  it('reuses settings already loaded during app startup', async () => {
    useSettings.setState({ loaded: true });
    await useSettings.getState().loadSettings();
    expect(api.getSettings).not.toHaveBeenCalled();
  });

  it('loads settings after a previous load failed so the UI retry can recover', async () => {
    vi.mocked(api.getSettings).mockResolvedValueOnce({ ...DEFAULT_SETTINGS });
    useSettings.setState({ error: 'Temporary failure', loaded: false });
    await useSettings.getState().loadSettings();
    expect(api.getSettings).toHaveBeenCalledTimes(1);
    expect(useSettings.getState().loaded).toBe(true);
  });

  it('posts ONLY changed keys to the server (AC 2)', async () => {
    vi.mocked(api.saveSettings).mockResolvedValueOnce({
      ...DEFAULT_SETTINGS,
      temperature: 1.2,
    });

    // Pass temperature change and identical max_turns
    const success = await useSettings.getState().updateSettings({
      temperature: 1.2,
      max_turns: DEFAULT_SETTINGS.max_turns,
    });

    expect(success).toBe(true);
    expect(api.saveSettings).toHaveBeenCalledTimes(1);
    expect(api.saveSettings).toHaveBeenCalledWith({ temperature: 1.2 });
  });

  it('does not send any request if no keys actually changed', async () => {
    const success = await useSettings.getState().updateSettings({
      temperature: DEFAULT_SETTINGS.temperature,
    });

    expect(success).toBe(true);
    expect(api.saveSettings).not.toHaveBeenCalled();
  });

  it('reverts settings and records error when server responds with 422 (AC 2)', async () => {
    const initialTemp = useSettings.getState().settings.temperature;

    // Simulate 422 validation failure from server
    vi.mocked(api.saveSettings).mockRejectedValueOnce(
      new ApiError(422, 'Temperature must be between 0.0 and 2.0'),
    );

    const success = await useSettings.getState().updateSettings({
      temperature: 2.5,
    });

    expect(success).toBe(false);
    // Setting reverted to original value
    expect(useSettings.getState().settings.temperature).toBe(initialTemp);
    // Error recorded
    expect(useSettings.getState().error).toContain('Temperature must be between 0.0 and 2.0');
  });
});

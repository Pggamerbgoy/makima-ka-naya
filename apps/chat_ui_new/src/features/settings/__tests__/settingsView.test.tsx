// @vitest-environment jsdom
import { cleanup, render, screen, fireEvent } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { api } from '../../../protocol/api';
import { DEFAULT_SETTINGS, useSettings } from '../../../state/settings';
import { SettingsView } from '../SettingsView';

vi.mock('../../../protocol/api', () => ({
  api: {
    getSettings: vi.fn(),
    saveSettings: vi.fn(),
    status: vi.fn().mockResolvedValue({ providers: { backends: {} } }),
    voiceCapabilities: vi.fn().mockResolvedValue({ model: 'default', server_ready: false, voices: [] }),
  },
  resolveWsUrl: vi.fn(() => 'ws://localhost/ws'),
}));

afterEach(() => {
  cleanup();
});

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(api.getSettings).mockResolvedValue({ ...DEFAULT_SETTINGS });
  useSettings.setState({
    settings: { ...DEFAULT_SETTINGS },
    loaded: false,
    loading: false,
    saving: false,
    lastSaved: null,
    error: null,
  });
});

describe('SettingsView', () => {
  it('renders general settings by default', async () => {
    render(<SettingsView />);
    expect(screen.getByText('System Settings')).not.toBeNull();
    const personaLabel = await screen.findByText('Assistant Persona');
    expect(personaLabel).not.toBeNull();
  });

  it('navigates across settings tabs (Model, Voice, Advanced)', async () => {
    render(<SettingsView />);
    await screen.findByText('Assistant Persona');

    // Switch to Model tab
    const modelTabBtn = screen.getByRole('tab', { name: /model/i });
    fireEvent.click(modelTabBtn);
    expect(screen.getByText(/max turns \(1 - 100\)/i)).not.toBeNull();
    expect(screen.getByText(/temperature \(0\.0 - 2\.0\)/i)).not.toBeNull();
    expect(screen.getByText(/system prompt \(max 8000 chars\)/i)).not.toBeNull();

    // Switch to Voice tab
    const voiceTabBtn = screen.getByRole('tab', { name: /voice/i });
    fireEvent.click(voiceTabBtn);
    expect(screen.getByText(/follow-up window \(1 - 30 s\)/i)).not.toBeNull();
    expect(screen.getByText(/voice speed \(0\.5 - 2\.0x\)/i)).not.toBeNull();

    // Switch to Advanced tab
    const advancedTabBtn = screen.getByRole('tab', { name: /advanced/i });
    fireEvent.click(advancedTabBtn);
    expect(screen.getByText(/custom websocket url/i)).not.toBeNull();
    expect(screen.getByRole('button', { name: /reset to defaults/i })).not.toBeNull();
  });

  it('opens confirmation Dialog on Reset to Defaults (AC 6)', async () => {
    render(<SettingsView />);
    await screen.findByText('Assistant Persona');

    const advancedTabBtn = screen.getByRole('tab', { name: /advanced/i });
    fireEvent.click(advancedTabBtn);

    const resetBtn = screen.getByRole('button', { name: /reset to defaults/i });
    fireEvent.click(resetBtn);

    expect(screen.getByText('Reset Settings to Defaults')).not.toBeNull();
    expect(screen.getByRole('button', { name: /confirm reset/i })).not.toBeNull();
  });

  it('renders ErrorState with retry when initial settings load fails', async () => {
    vi.mocked(api.getSettings).mockRejectedValueOnce(new Error('Settings backend offline'));
    render(<SettingsView />);

    expect(await screen.findByText('Failed to load settings')).not.toBeNull();
    expect(screen.getByText('Settings backend offline')).not.toBeNull();
    expect(screen.getByRole('button', { name: /retry/i })).not.toBeNull();
  });
});

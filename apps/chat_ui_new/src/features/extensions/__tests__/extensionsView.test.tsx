// @vitest-environment jsdom
import { cleanup, render, screen, fireEvent } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { api } from '../../../protocol/api';
import type { Connector, PluginCatalogItem, PluginItem, ToolInfo } from '../../../protocol/types';
import { ExtensionsView } from '../ExtensionsView';

vi.mock('../../../protocol/api', () => ({
  api: {
    listConnectors: vi.fn(),
    setConnectorEnabled: vi.fn(),
    checkConnector: vi.fn(),
    configureConnector: vi.fn(),
    disconnectConnector: vi.fn(),
    listTools: vi.fn(),
    setToolEnabled: vi.fn(),
    checkTool: vi.fn(),
    listPlugins: vi.fn(),
    pluginCatalog: vi.fn(),
    togglePlugin: vi.fn(),
    deletePlugin: vi.fn(),
    syncPlugins: vi.fn(),
  },
}));

afterEach(() => {
  cleanup();
});

const mockConnectors: Connector[] = [
  {
    id: 'github',
    name: 'GitHub Integration',
    category: 'vcs',
    enabled: true,
    health: 'ready',
    description: 'Access repositories, PRs, and issues.',
  },
];

const mockTools: ToolInfo[] = [
  {
    type: 'run_bash',
    function: { name: 'run_bash', description: 'Executes shell command' },
    category: 'system',
    enabled: true,
    is_destructive: true,
    live: true,
  },
];

const mockPlugins: PluginItem[] = [
  {
    id: 'playwright-plugin',
    name: 'Playwright Browser',
    kind: 'automation',
    enabled: true,
    trusted: true,
    description: 'Automates browser operations.',
    tools_count: 5,
    health: 'ready',
  },
];

const mockCatalog: PluginCatalogItem[] = [
  {
    id: 'slack-bot',
    name: 'Slack Notifier',
    category: 'messaging',
    kind: 'connector',
    description: 'Post messages to channels',
    auth_type: 'oauth',
  },
];

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(api.listConnectors).mockResolvedValue(mockConnectors);
  vi.mocked(api.listTools).mockResolvedValue(mockTools);
  vi.mocked(api.listPlugins).mockResolvedValue(mockPlugins);
  vi.mocked(api.pluginCatalog).mockResolvedValue(mockCatalog);
});

describe('ExtensionsView', () => {
  it('renders Connectors tab with masked password input for secrets (AC 3)', async () => {
    render(<ExtensionsView />);
    expect(screen.getByText('Extensions & Integrations')).not.toBeNull();

    // Await connectors load
    const connectorTitle = await screen.findByText('GitHub Integration');
    expect(connectorTitle).not.toBeNull();

    // Open configure dialog
    const configBtn = screen.getByRole('button', { name: /configure/i });
    fireEvent.click(configBtn);

    // Verify secret input is masked
    const secretInput = screen.getByPlaceholderText(/enter token secret/i);
    expect(secretInput).not.toBeNull();
    expect(secretInput.getAttribute('type')).toBe('password');
    expect(secretInput.getAttribute('autocomplete')).toBe('off');

    // Submit credential + bridge_url and verify backend contract payload keys
    vi.mocked(api.configureConnector).mockResolvedValueOnce({ ...mockConnectors[0]! });
    fireEvent.change(secretInput, { target: { value: 'ghp_secret_123' } });
    fireEvent.change(screen.getByPlaceholderText(/https:\/\/api\.service\.com/i), {
      target: { value: 'https://bridge.local' },
    });
    fireEvent.click(screen.getByRole('button', { name: /save credentials/i }));

    await vi.waitFor(() => {
      expect(api.configureConnector).toHaveBeenCalledWith('github', {
        credential: 'ghp_secret_123',
        bridge_url: 'https://bridge.local',
      });
    });
  });

  it('requires confirmation Dialog before disconnecting a connector (AC 6)', async () => {
    render(<ExtensionsView />);
    await screen.findByText('GitHub Integration');

    // Click disconnect button
    const disconnectBtn = screen.getByRole('button', { name: /disconnect github integration/i });
    fireEvent.click(disconnectBtn);

    // Verify confirmation Dialog appears
    expect(screen.getByRole('heading', { name: /confirm disconnect/i })).not.toBeNull();
    expect(screen.getByRole('button', { name: /confirm disconnect/i })).not.toBeNull();
  });

  it('renders Tools tab with category filter and destructive tool warning', async () => {
    render(<ExtensionsView />);

    // Switch to Tools tab
    const toolsTabBtn = screen.getByRole('tab', { name: /^tools/i });
    fireEvent.click(toolsTabBtn);

    const toolRow = await screen.findByText('run_bash');
    expect(toolRow).not.toBeNull();
    expect(screen.getByText(/destructive/i)).not.toBeNull();
  });

  it('renders Plugins tab with catalog and uninstall confirmation Dialog (AC 6)', async () => {
    render(<ExtensionsView />);

    // Switch to Plugins tab
    const pluginsTabBtn = screen.getByRole('tab', { name: /^plugins/i });
    fireEvent.click(pluginsTabBtn);

    const pluginTitle = await screen.findByText('Playwright Browser');
    expect(pluginTitle).not.toBeNull();
    expect(screen.getByText('Slack Notifier')).not.toBeNull();

    // Click uninstall
    const uninstallBtn = screen.getByRole('button', { name: /uninstall/i });
    fireEvent.click(uninstallBtn);

    expect(screen.getByRole('heading', { name: /confirm uninstall/i })).not.toBeNull();
    expect(screen.getByRole('button', { name: /confirm uninstall/i })).not.toBeNull();
  });
});

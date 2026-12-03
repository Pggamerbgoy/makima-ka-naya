// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { useState } from 'react';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { api } from '../../../protocol/api';
import { PluginWizardDialog } from '../PluginWizardDialog';

vi.mock('../../../protocol/api', () => ({
  api: { discoverPlugin: vi.fn(), installPlugin: vi.fn() },
}));

afterEach(cleanup);

const discovery = {
  ok: true,
  source_url: 'https://example.test/openapi.json',
  plugin_type: 'openapi',
  name: 'Example',
  description: 'Example service',
  auth_type: 'none',
  endpoints: [],
  endpoints_count: 0,
};

describe('PluginWizardDialog', () => {
  it('clears stale discovery details when the source URL changes', async () => {
    vi.mocked(api.discoverPlugin).mockResolvedValue(discovery);
    render(<PluginWizardDialog open onClose={() => {}} onInstalled={async () => {}} />);
    const url = screen.getByRole('textbox', { name: 'Plugin discovery URL' });
    fireEvent.change(url, { target: { value: 'https://example.test/openapi.json' } });
    fireEvent.click(screen.getByRole('button', { name: 'Discover' }));
    expect(await screen.findByText('Example service')).toBeTruthy();

    fireEvent.change(url, { target: { value: 'https://other.test/openapi.json' } });
    expect(screen.queryByText('Example service')).toBeNull();
    expect((screen.getByRole('button', { name: 'Install Plugin' }) as HTMLButtonElement).disabled).toBe(true);
  });

  it('ignores discovery results that return after the dialog closes', async () => {
    let resolveDiscovery!: (value: typeof discovery) => void;
    vi.mocked(api.discoverPlugin).mockReturnValue(new Promise((resolve) => { resolveDiscovery = resolve; }));
    function Harness() {
      const [open, setOpen] = useState(true);
      return <>
        <button onClick={() => setOpen((current) => !current)}>Toggle wizard</button>
        <PluginWizardDialog open={open} onClose={() => setOpen(false)} onInstalled={async () => {}} />
      </>;
    }
    render(<Harness />);
    fireEvent.change(screen.getByRole('textbox', { name: 'Plugin discovery URL' }), {
      target: { value: 'https://example.test/openapi.json' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Discover' }));
    fireEvent.click(screen.getByRole('button', { name: 'Toggle wizard' }));
    resolveDiscovery(discovery);
    await Promise.resolve();
    fireEvent.click(screen.getByRole('button', { name: 'Toggle wizard' }));
    expect(screen.queryByText('Example service')).toBeNull();
  });
});

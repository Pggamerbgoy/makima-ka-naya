// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { api } from '../../../protocol/api';
import type { SystemStatus } from '../../../protocol/types';
import { SystemView } from '../SystemView';

vi.mock('../../../protocol/api', () => ({
  api: {
    status: vi.fn(),
    diagnostics: vi.fn(),
    telemetry: vi.fn(),
  },
}));

afterEach(() => {
  vi.useRealTimers();
  cleanup();
});

const mockStatus: SystemStatus = {
  status: 'healthy',
  system: {
    cpu_percent: 24,
    ram_percent: 58,
  },
  providers: {
    configured_backends: 2,
    backends: {
      'gemini-flash': {
        id: 'gemini-flash',
        model: 'gemini-2.0-flash',
        adapter: 'google_genai',
        available: true,
        status: 'ready',
        latency_ms: 180,
        latency_tier: 'fast',
      },
      'claude-sonnet': {
        id: 'claude-sonnet',
        model: 'claude-3-5-sonnet',
        adapter: 'anthropic',
        available: false,
        status: 'quota_exhausted',
        quota_exhausted: true,
      },
    },
    cache: {
      total_requests: 120,
      cache_hits: 84,
      cache_hit_rate: 0.7,
      total_prompt_tokens: 50000,
      total_cached_tokens: 35000,
      estimated_token_savings_pct: 70,
    },
  },
  settings: {} as unknown as SystemStatus['settings'],
};

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(api.status).mockResolvedValue(mockStatus);
  vi.mocked(api.diagnostics).mockResolvedValue({ env: 'development', uptime_s: 3600 });
});

describe('SystemView', () => {
  it('renders hardware metrics and backends table upon successful load (AC 4)', async () => {
    render(<SystemView />);

    expect(screen.getByText('System Status & Telemetry')).not.toBeNull();

    // Await async fetch
    const cpuMetric = await screen.findByText('24%');
    expect(cpuMetric).not.toBeNull();
    expect(screen.getByText('58%')).not.toBeNull();
    expect(screen.getByText('70.0%')).not.toBeNull();

    // Backend table rows
    expect(screen.getByText('gemini-flash')).not.toBeNull();
    expect(screen.getByText('claude-sonnet')).not.toBeNull();
    expect(screen.getByText(/quota exhausted/i)).not.toBeNull();
  });

  it('renders error notice with retry action when API call fails', async () => {
    vi.mocked(api.status).mockRejectedValueOnce(new Error('Connection to backend refused'));

    render(<SystemView />);
    const errorNotice = await screen.findByText('Connection to backend refused');
    expect(errorNotice).not.toBeNull();
    expect(screen.getByRole('button', { name: /retry/i })).not.toBeNull();
  });

  it('polls every 10s without an infinite update loop on state changes', async () => {
    vi.useFakeTimers();
    render(<SystemView />);

    await vi.advanceTimersByTimeAsync(0);
    expect(api.status).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(10_000);
    expect(api.status).toHaveBeenCalledTimes(2);
  });
});

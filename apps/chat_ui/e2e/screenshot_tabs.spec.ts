import { test, expect, type Page } from '@playwright/test';
import * as path from 'path';

const scratchDir = path.resolve('..', '..', 'scratch');

const baseSettings = {
  theme: 'dark',
  persona: 'Makima',
  active_backend: 'demo',
  language: 'en',
  max_turns: 15,
  temperature: 0.7,
  response_density: 'balanced',
  local_session_persistence: true,
  read_aloud: false,
  wake_word_enabled: true,
  voice_name: 'Aoede',
  voice_speed: 1,
  ws_url: '/ws',
  system_prompt: '',
  thinking_mode: 'off',
};

async function mockLocalApi(page: Page) {
  let currentSettings = { ...baseSettings };

  await page.route('**/api/**', async (route) => {
    const url = new URL(route.request().url());
    const method = route.request().method();
    const body =
      method === 'POST'
        ? (JSON.parse(route.request().postData() || '{}') as Record<string, unknown>)
        : {};
    let payload: unknown = {};

    if (url.pathname === '/api/status') {
      payload = {
        status: 'operational',
        system: { cpu_percent: 24, ram_percent: 58, disk_percent: 41 },
        providers: {
          configured_backends: 2,
          backends: {
            demo: {
              id: 'demo',
              model: 'Hermes 3 Llama-3.1 70B',
              adapter: 'vllm',
              available: true,
              status: 'available',
              latency_tier: 'fast',
              latency_ms: 124,
            },
            gemini: {
              id: 'gemini',
              model: 'Gemini 2.5 Pro',
              adapter: 'google_genai',
              available: true,
              status: 'available',
              latency_tier: 'balanced',
              latency_ms: 380,
            },
          },
          cache: {
            total_requests: 142,
            cache_hits: 89,
            cache_hit_rate: 0.627,
            total_prompt_tokens: 384000,
            total_cached_tokens: 241000,
            estimated_token_savings_pct: 62.7,
          },
        },
        settings: currentSettings,
      };
    } else if (url.pathname === '/api/settings') {
      payload = { settings: currentSettings, saved: true };
    } else if (url.pathname === '/api/connectors') {
      payload = {
        connectors: [
          {
            id: 'playwright',
            name: 'Playwright Desktop Browser',
            category: 'automation',
            auth_type: 'none',
            enabled: true,
            configured: true,
            health: 'ready',
            description: 'Automates browser actions in visible desktop mode.',
            detail: 'Engine: Chromium',
            supported: true,
          },
          {
            id: 'terminal',
            name: 'Local Shell Runtime',
            category: 'system',
            auth_type: 'none',
            enabled: true,
            configured: true,
            health: 'ready',
            description: 'Local PowerShell execution environment.',
            detail: 'PID 18420',
            supported: true,
          },
        ],
      };
    } else if (url.pathname === '/api/tools') {
      payload = { tools: [] };
    } else if (url.pathname === '/api/telemetry') {
      payload = {
        events: [
          { type: 'model_invoke', model: 'Hermes 3', ts: Date.now() - 4000 },
          { type: 'tool_call', name: 'read_file', ts: Date.now() - 3000 },
          { type: 'tool_complete', name: 'read_file', duration_ms: 45, ts: Date.now() - 2500 },
          { type: 'synthesis_complete', tokens: 840, ts: Date.now() - 1000 },
        ],
      };
    } else if (url.pathname === '/api/voice/capabilities') {
      payload = {
        model: 'Gemini Live',
        server_ready: true,
        voices: ['Aoede'],
        input_sample_rate_hz: 16000,
        output_sample_rate_hz: 24000,
        credentials_exposed: false,
      };
    } else if (url.pathname === '/api/diagnostics') {
      payload = { credentials_exposed: false };
    } else if (url.pathname.startsWith('/api/plugins')) {
      payload = { ok: true, plugins: [], catalog: [], count: 0 };
    } else if (url.pathname === '/api/sessions') {
      payload = { sessions: [] };
    }

    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(payload),
    });
  });
}

test('capture tabs screenshots: Telemetry and Artifacts', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await mockLocalApi(page);

  await page.goto('/');
  await page.waitForTimeout(400);

  // Click Telemetry tab
  await page.getByRole('tab', { name: 'Telemetry' }).click();
  await page.waitForTimeout(400);
  await page.screenshot({ path: path.join(scratchDir, 'makima_telemetry_dark.png'), fullPage: true });

  // Click Artifacts tab
  await page.getByRole('tab', { name: 'Artifacts' }).click();
  await page.waitForTimeout(400);
  await page.screenshot({ path: path.join(scratchDir, 'makima_artifacts_dark.png'), fullPage: true });
});

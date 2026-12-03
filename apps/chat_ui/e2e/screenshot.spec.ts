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
        system: { cpu_percent: 12, ram_percent: 42, disk_percent: 38 },
        providers: {
          configured_backends: 1,
          backends: {
            demo: {
              id: 'demo',
              model: 'Demo model',
              adapter: 'mock',
              available: true,
              status: 'available',
              latency_tier: 'fast',
            },
          },
          cache: {
            total_requests: 20,
            cache_hits: 9,
            cache_hit_rate: 0.45,
            total_prompt_tokens: 18400,
            total_cached_tokens: 8200,
            estimated_token_savings_pct: 44.6,
          },
        },
        settings: currentSettings,
      };
    } else if (url.pathname === '/api/settings' && method === 'GET') {
      payload = { settings: currentSettings };
    } else if (url.pathname === '/api/settings' && method === 'POST') {
      currentSettings = { ...currentSettings, ...body };
      payload = { settings: currentSettings, saved: true };
    } else if (url.pathname === '/api/connectors') {
      payload = {
        connectors: [
          {
            id: 'whatsapp',
            name: 'WhatsApp Web',
            category: 'messaging',
            auth_type: 'phone',
            enabled: false,
            configured: false,
            health: 'not_configured',
            description: 'Send and receive WhatsApp messages.',
            detail: 'Authorization required.',
            supported: true,
          },
        ],
      };
    } else if (url.pathname === '/api/tools') {
      payload = {
        tools: [
          {
            type: 'function',
            function: { name: 'search_demo', description: 'Search demo data' },
            enabled: true,
            category: 'search',
            is_destructive: false,
            live: true,
            status: 'ready',
          },
        ],
      };
    } else if (url.pathname === '/api/telemetry') {
      payload = {
        events: [{ type: 'provider_ready', backend: 'demo', ts: 1000 }],
      };
    } else if (url.pathname === '/api/voice/capabilities') {
      payload = {
        model: 'Gemini Live',
        server_ready: false,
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

test('capture scratch screenshots of Makima Autonomous Studio Workbench', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await mockLocalApi(page);

  // 1. Dark Theme - Pure Blank Wiped Canvas
  await page.goto('/');
  await page.evaluate(() => localStorage.clear());
  await page.reload();
  await page.waitForTimeout(400);
  await page.screenshot({ path: path.join(scratchDir, 'makima_pure_blank_dark.png'), fullPage: true });

  // 1b. Dark Theme - Focused Composer
  await page.locator('textarea.mk-composer-input').focus();
  await page.waitForTimeout(200);
  await page.screenshot({ path: path.join(scratchDir, 'makima_composer_focused_dark.png'), fullPage: true });

  // 2. Light Theme - Pure Blank Wiped Canvas
  await page.evaluate(() => {
    document.documentElement.setAttribute('data-theme', 'light');
  });
  await page.waitForTimeout(300);
  await page.screenshot({ path: path.join(scratchDir, 'makima_pure_blank_light.png'), fullPage: true });
});

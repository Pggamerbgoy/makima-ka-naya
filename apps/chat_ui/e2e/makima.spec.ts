import { test, expect, type Page } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';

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
          {
            id: 'github',
            name: 'GitHub',
            category: 'developer',
            auth_type: 'token',
            enabled: false,
            configured: false,
            health: 'not_configured',
            description: 'Repositories and pull requests.',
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
    } else if (url.pathname === '/api/plugins' && method === 'GET') {
      payload = {
        plugins: [
          {
            id: 'demo_plugin',
            name: 'Demo OpenAPI',
            kind: 'openapi',
            enabled: true,
            trusted: true,
            description: 'Verified OpenAPI test extension',
            tools_count: 2,
            health: 'ready',
          },
        ],
        count: 1,
      };
    } else if (url.pathname === '/api/plugins/catalog' && method === 'GET') {
      payload = {
        catalog: [
          {
            id: 'open_meteo',
            name: 'Open-Meteo Weather',
            category: 'Data & Environment',
            kind: 'openapi',
            description: 'Worldwide weather forecast API.',
            author: 'Open-Meteo',
            homepage: 'https://open-meteo.com',
            base_url: 'https://api.open-meteo.com',
            auth_type: 'none',
          },
        ],
        count: 1,
      };
    } else if (url.pathname.startsWith('/api/plugins')) {
      payload = { ok: true, plugins: [], loaded: 1 };
    } else if (url.pathname === '/api/sessions' && method === 'GET') {
      payload = {
        sessions: [
          {
            id: 'sess-1',
            title: 'Python Snippet',
            active_backend: 'demo',
            pinned: false,
            archived: false,
            created_at: Date.now(),
            updated_at: Date.now(),
            message_count: 2,
            preview: 'code snippet',
          },
        ],
      };
    } else if (url.pathname === '/api/sessions/sess-1') {
      payload = {
        session: {
          id: 'sess-1',
          title: 'Python Snippet',
          active_backend: 'demo',
          pinned: false,
          archived: false,
          created_at: Date.now(),
          updated_at: Date.now(),
          message_count: 2,
          preview: 'code snippet',
          messages: [
            { id: 'msg-1', role: 'user', content: 'Generate python code', created_at: 1000 },
            {
              id: 'msg-2',
              role: 'assistant',
              content: 'Here is your snippet:\n\n```python\nprint("canvas test")\n```',
              created_at: 1001,
            },
          ],
        },
      };
    } else if (url.pathname.startsWith('/api/connectors/')) {
      const id = url.pathname.split('/')[3];
      payload = {
        connector: {
          id,
          name: id === 'whatsapp' ? 'WhatsApp Web' : 'GitHub',
          enabled: Boolean(body.enabled ?? true),
          configured: false,
          health: Boolean(body.enabled ?? true) ? 'not_configured' : 'disabled',
          description: 'External integration',
          detail: 'Authorization required.',
        },
        ok: false,
      };
    } else if (url.pathname.startsWith('/api/tools/')) {
      payload = {
        name: 'search_demo',
        enabled: Boolean(body.enabled ?? true),
        status: 'ready',
        ok: true,
      };
    } else {
      await route.continue();
      return;
    }

    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(payload),
    });
  });

  await page.route('**/health', async (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ status: 'ok', version: '2.0.0' }),
    }),
  );
}

test.beforeEach(async ({ page }) => {
  await mockLocalApi(page);
});

test('renders start brief, opens every settings surface, and closes with Escape', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByRole('heading', { name: 'Ready for your next instruction.' })).toBeVisible();
  await expect(page.locator('aside.mk-rail')).toBeVisible();

  // Verify desktop sidebar collapse into 56px slim icon rail and smooth expand back
  await page.getByRole('button', { name: 'Collapse sidebar' }).click();
  await expect(page.locator('.mk-rail.is-collapsed')).toBeVisible();
  await expect(page.locator('.mk-rail-slim')).toBeVisible();
  await page.waitForTimeout(250);
  const collapsedBox = await page.locator('aside.mk-rail').boundingBox();
  expect(Math.round(collapsedBox?.width ?? 0)).toBe(56);

  // Verify slim rail buttons are accessible and unique
  await expect(page.getByRole('button', { name: 'Expand sidebar' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'New session' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Makima status' })).toBeVisible();

  // Expand sidebar back
  await page.getByRole('button', { name: 'Expand sidebar' }).click();
  await expect(page.locator('.mk-rail-slim')).toBeHidden();
  await page.waitForTimeout(250);
  const expandedBox = await page.locator('aside.mk-rail').boundingBox();
  expect(Math.round(expandedBox?.width ?? 0)).toBeGreaterThanOrEqual(250);

  await page.getByRole('button', { name: 'Settings' }).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog).toBeVisible();

  for (const label of ['Models', 'General', 'Connectors', 'Voice', 'Developer', 'Tools']) {
    await dialog.getByRole('tab', { name: new RegExp(`^${label}`) }).click();
    await expect(dialog.getByRole('heading', { name: label, exact: true })).toBeVisible();
  }

  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
});

test('passes WCAG axe audit across dark and light themes including settings dialog', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByRole('heading', { name: 'Ready for your next instruction.' })).toBeVisible();

  const darkResults = await new AxeBuilder({ page }).analyze();
  expect(darkResults.violations).toEqual([]);

  await page.getByRole('button', { name: 'Settings' }).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog).toBeVisible();
  const darkModalResults = await new AxeBuilder({ page }).include('[role="dialog"]').analyze();
  expect(darkModalResults.violations).toEqual([]);

  await dialog.getByRole('tab', { name: /^General/ }).click();
  await dialog.getByLabel('Theme').selectOption('light');
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
  await page.waitForTimeout(300);

  const lightModalResults = await new AxeBuilder({ page }).include('[role="dialog"]').analyze();
  expect(lightModalResults.violations).toEqual([]);

  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
  await page.waitForTimeout(300);

  const lightPageResults = await new AxeBuilder({ page }).analyze();
  expect(lightPageResults.violations).toEqual([]);
});

test('shows connectors, extensions hub tabs, and attachment controls cleanly', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('button', { name: 'Settings' }).click();
  const settingsDialog = page.getByRole('dialog');
  await settingsDialog.getByRole('tab', { name: /^Connectors/ }).click();
  await expect(settingsDialog.getByText('WhatsApp Web')).toBeVisible();
  await expect(settingsDialog.getByText('GitHub')).toBeVisible();
  await settingsDialog.getByRole('button', { name: /Close settings/ }).click();
  await expect(settingsDialog).toBeHidden();

  await page.getByRole('button', { name: 'Extensions' }).click();
  const pluginsDialog = page.getByRole('dialog');
  await expect(pluginsDialog.getByRole('heading', { name: 'Extensions Hub' })).toBeVisible();

  for (const tabLabel of ['Connect OpenAPI', 'Installed', 'Marketplace', 'Import MCP JSON']) {
    await pluginsDialog.getByRole('tab', { name: new RegExp(`^${tabLabel}`) }).click();
  }
  await expect(pluginsDialog.getByRole('heading', { name: 'Import Claude Desktop Configuration' })).toBeVisible();
  await pluginsDialog.getByRole('tab', { name: /^Installed/ }).click();
  await expect(pluginsDialog.getByText('Demo OpenAPI')).toBeVisible();

  const pluginsAxe = await new AxeBuilder({ page }).include('[role="dialog"]').analyze();
  expect(pluginsAxe.violations).toEqual([]);

  await page.keyboard.press('Escape');
  await expect(pluginsDialog).toBeHidden();
  await expect(page.getByRole('button', { name: 'Attach files' })).toBeVisible();
});

test('accepts bounded text attachment and navigates across workspace tabs', async ({ page }) => {
  await page.goto('/');
  await page.locator('input[type="file"]').setInputFiles({
    name: 'notes.md',
    mimeType: 'text/markdown',
    buffer: Buffer.from('# Release notes\nReady'),
  });
  await expect(page.getByText('notes.md')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Remove notes.md' })).toBeVisible();
  await page.getByRole('button', { name: 'Remove notes.md' }).click();
  await expect(page.getByText('notes.md')).toBeHidden();

  // Test navigation across tabs directly
  await page.getByRole('tab', { name: 'Telemetry' }).click();
  await expect(page.getByRole('heading', { name: 'System telemetry' })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Prompt cache efficiency' })).toBeVisible();

  await page.getByRole('tab', { name: 'Artifacts' }).click();
  await expect(page.getByRole('heading', { name: 'Saved artifacts' })).toBeVisible();

  await page.getByRole('tab', { name: 'Dialogue' }).click();
  await expect(page.getByRole('heading', { name: 'Ready for your next instruction.' })).toBeVisible();
});

test('supports narrow desktop, mobile navigation drawer, and reduced-motion rendering', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.setViewportSize({ width: 640, height: 720 });
  await page.goto('/');
  await expect(page.getByRole('heading', { name: 'Ready for your next instruction.' })).toBeVisible();

  const toggleNav = page.getByRole('button', { name: 'Toggle workspace navigation' });
  await expect(toggleNav).toBeVisible();
  await expect(page.locator('aside.mk-rail')).toBeHidden();
  await toggleNav.click();
  await expect(page.locator('aside.mk-rail.is-mobile-open')).toBeVisible();

  const duration = await page
    .locator('.mk-brief')
    .evaluate((node) => getComputedStyle(node).animationDuration);
  expect(['0.001ms', '1e-06s']).toContain(duration);

  await page.locator('.mk-rail-scrim').click();
  await expect(page.locator('aside.mk-rail.is-mobile-open')).toBeHidden();

  await page.setViewportSize({ width: 375, height: 812 });
  const hasHorizontalOverflow = await page.evaluate(
    () => document.documentElement.scrollWidth > window.innerWidth,
  );
  expect(hasHorizontalOverflow).toBe(false);
});

test('supports overlay Spotlight HUD mode without left workbench rail', async ({ page }) => {
  await page.setViewportSize({ width: 560, height: 680 });
  await page.goto('/?overlay=true');

  await expect(page.locator('.mk-app.is-overlay')).toBeVisible();
  await expect(page.locator('aside.mk-rail')).toHaveCount(0);
  await expect(page.getByLabel('Message Makima')).toBeVisible();

  const hasHorizontalOverflow = await page.evaluate(
    () => document.documentElement.scrollWidth > window.innerWidth,
  );
  expect(hasHorizontalOverflow).toBe(false);
});

test('renders rich demo artifacts and cache telemetry cleanly', async ({ page }) => {
  await page.goto('/?demo');
  await expect(page.getByText('Editorial Dialogue Stream')).toBeVisible();
  await expect(page.locator('.mk-chart-summary')).toBeVisible();
  await expect(page.locator('.mk-diagram-stage')).toBeVisible();

  await page.getByRole('tab', { name: /^Artifacts/ }).click();
  await expect(page.getByRole('heading', { name: 'Saved artifacts' })).toBeVisible();

  await page.getByRole('tab', { name: /^Telemetry/ }).click();
  await expect(page.getByRole('heading', { name: 'Prompt cache efficiency' })).toBeVisible();
  await expect(page.getByText('45% hit rate')).toBeVisible();
});

test('opens interactive Canvas split editor, edits buffer, toggles modes, and saves changes', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('button', { name: /Python Snippet/ }).click();
  await expect(page.getByText('print("canvas test")').first()).toBeVisible();

  await page.getByRole('button', { name: 'Open in Canvas' }).first().click();
  const canvasDrawer = page.locator('aside[aria-label="Canvas Workspace"]');
  await expect(canvasDrawer).toBeVisible();
  await expect(canvasDrawer.getByText('Synced', { exact: true })).toBeVisible();

  await canvasDrawer.getByRole('tab', { name: 'Split' }).click();
  await expect(canvasDrawer.locator('.mk-canvas-body.mode-split')).toBeVisible();

  await canvasDrawer.getByRole('tab', { name: 'Preview' }).click();
  await expect(canvasDrawer.locator('.mk-canvas-body.mode-preview')).toBeVisible();

  await canvasDrawer.getByRole('tab', { name: 'Edit' }).click();
  await expect(canvasDrawer.locator('.mk-canvas-body.mode-edit')).toBeVisible();

  const textarea = canvasDrawer.getByLabel('Canvas content editor');
  await textarea.fill('print("canvas test - modified")');
  await expect(canvasDrawer.getByText('Unsaved edits', { exact: true })).toBeVisible();

  await canvasDrawer.getByRole('button', { name: 'Save changes' }).click();
  await expect(canvasDrawer.getByText('Synced', { exact: true })).toBeVisible();

  await expect(canvasDrawer.getByText('Makima Canvas Assistant')).toBeVisible();
  await expect(canvasDrawer.getByRole('button', { name: 'Fix bugs & optimize' })).toBeVisible();
  await expect(canvasDrawer.getByRole('button', { name: 'Add comments & docs' })).toBeVisible();

  await canvasDrawer.getByRole('button', { name: 'Close Canvas' }).click();
  await expect(canvasDrawer).toBeHidden();
});

import { test, expect, type Page } from '@playwright/test';
import * as path from 'path';

const scratchDir = path.resolve('..', '..', 'scratch');

test('capture demo stream and canvas screenshots', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });

  // 1. Dark Mode Demo Stream (Top)
  await page.goto('/?demo');
  await page.waitForTimeout(400);
  await page.screenshot({ path: path.join(scratchDir, 'makima_demo_stream_top_dark.png'), fullPage: true });

  // 2. Dark Mode Demo Stream (Scrolled Down to Diagram & Table)
  await page.evaluate(() => {
    const el = document.querySelector('.mk-chat-scroll');
    if (el) el.scrollTop = 500;
  });
  await page.waitForTimeout(400);
  await page.screenshot({ path: path.join(scratchDir, 'makima_demo_stream_scrolled_dark.png'), fullPage: true });

  // 3. Open Canvas in Demo
  const canvasBtn = page.getByRole('button', { name: 'Open in Canvas' }).first();
  if (await canvasBtn.isVisible()) {
    await canvasBtn.click();
    await page.waitForTimeout(400);
    await page.screenshot({ path: path.join(scratchDir, 'makima_demo_canvas_dark.png'), fullPage: true });
  }

  // 4. Light Mode Demo Stream
  await page.evaluate(() => {
    document.documentElement.setAttribute('data-theme', 'light');
    const el = document.querySelector('.mk-chat-scroll');
    if (el) el.scrollTop = 500;
  });
  await page.waitForTimeout(400);
  await page.screenshot({ path: path.join(scratchDir, 'makima_demo_stream_light.png'), fullPage: true });
});

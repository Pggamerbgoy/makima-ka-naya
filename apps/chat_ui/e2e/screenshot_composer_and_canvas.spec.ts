import { test, expect, type Page } from '@playwright/test';
import * as path from 'path';

const scratchDir = path.resolve('..', '..', 'scratch');

test('capture screenshots of decongested composer and canvas attachment inspection', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });

  await page.goto('/');
  await page.evaluate(() => localStorage.clear());
  await page.reload();
  await page.waitForTimeout(400);

  // 1. Attach a python script
  await page.locator('input[type="file"]').setInputFiles({
    name: 'system_architecture.py',
    mimeType: 'text/x-python',
    buffer: Buffer.from(`"""Makima Autonomous Orchestrator System Architecture."""

from dataclasses import dataclass
from typing import Dict, List, Optional

@dataclass
class SwarmNode:
    name: str
    role: str
    status: str = "active"

def calibrate_pareto_router(models: List[str]) -> Dict[str, float]:
    """Returns optimal latency-quality Pareto weights."""
    return {m: 0.95 for m in models}
`),
  });

  // Type a prompt in the composer
  const composer = page.locator('textarea.mk-composer-input');
  await composer.fill('Review the attached system_architecture.py and verify swarm concurrency invariants.');
  await composer.focus();
  await page.waitForTimeout(300);

  // Take screenshot of decongested composer with attachment chip & no blue glowing border
  await page.screenshot({
    path: path.join(scratchDir, 'makima_composer_decongested.png'),
    fullPage: true,
  });

  // Click on the attachment chip to inspect in Canvas
  const previewChip = page.getByRole('button', { name: 'Preview system_architecture.py in Canvas' });
  await previewChip.click();
  await page.waitForTimeout(500);

  // Take screenshot of Canvas side-by-side inspection
  await page.screenshot({
    path: path.join(scratchDir, 'makima_attachment_canvas_inspection.png'),
    fullPage: true,
  });

  // Light theme screenshot
  await page.evaluate(() => {
    document.documentElement.setAttribute('data-theme', 'light');
  });
  await page.waitForTimeout(300);
  await page.screenshot({
    path: path.join(scratchDir, 'makima_canvas_light_mode.png'),
    fullPage: true,
  });
});

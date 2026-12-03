// @vitest-environment jsdom
import { describe, it, expect } from 'vitest';
import * as fs from 'fs';
import * as path from 'path';

describe('Phase 7: Hardening, Security, and Accessibility Pass', () => {
  const rootDir = path.resolve(__dirname, '../../');
  const indexHtmlPath = path.resolve(rootDir, 'index.html');
  const srcDir = path.resolve(rootDir, 'src');

  it('1. Enforces strict Content Security Policy in index.html with WebSocket support', () => {
    expect(fs.existsSync(indexHtmlPath)).toBe(true);
    const html = fs.readFileSync(indexHtmlPath, 'utf-8');

    // CSP meta tag present
    expect(html).toContain('http-equiv="Content-Security-Policy"');

    // WebSocket allowed in connect-src
    expect(html).toMatch(/connect-src[^;]*\bws:/);
    expect(html).toMatch(/connect-src[^;]*\bwss:/);

    // Sandboxed frame directives
    expect(html).toMatch(/frame-src[^;]*\bblob:/);
    expect(html).toMatch(/frame-src[^;]*\bdata:/);
  });

  it('2. Invariant: allow-same-origin is strictly prohibited across all source code and markup', () => {
    function scanDir(dir: string): string[] {
      const results: string[] = [];
      const entries = fs.readdirSync(dir, { withFileTypes: true });
      for (const entry of entries) {
        const fullPath = path.join(dir, entry.name);
        if (entry.isDirectory()) {
          results.push(...scanDir(fullPath));
        } else if (/\.(tsx?|html|css|json)$/.test(entry.name) && !entry.name.includes('.test.')) {
          const content = fs.readFileSync(fullPath, 'utf-8');
          if (content.includes('allow-same-origin')) {
            results.push(fullPath);
          }
        }
      }
      return results;
    }

    const violations = scanDir(srcDir);
    expect(violations).toEqual([]);
  });

  it('3. Invariant: dangerouslySetInnerHTML is strictly prohibited across all component code', () => {
    function scanDir(dir: string): string[] {
      const results: string[] = [];
      const entries = fs.readdirSync(dir, { withFileTypes: true });
      for (const entry of entries) {
        const fullPath = path.join(dir, entry.name);
        if (entry.isDirectory()) {
          results.push(...scanDir(fullPath));
        } else if (/\.(tsx?)$/.test(entry.name) && !entry.name.includes('.test.')) {
          const content = fs.readFileSync(fullPath, 'utf-8');
          // Match actual code usage of dangerouslySetInnerHTML
          const lines = content.split('\n');
          for (const line of lines) {
            const trimmed = line.trim();
            if (trimmed.startsWith('*') || trimmed.startsWith('//')) continue;
            if (trimmed.includes('dangerouslySetInnerHTML=')) {
              results.push(fullPath);
              break;
            }
          }
        }
      }
      return results;
    }

    const violations = scanDir(srcDir);
    expect(violations).toEqual([]);
  });

  it('4. Acceptance Criterion 1: Zero console statements in production source files', () => {
    function scanDir(dir: string): string[] {
      const results: string[] = [];
      const entries = fs.readdirSync(dir, { withFileTypes: true });
      for (const entry of entries) {
        const fullPath = path.join(dir, entry.name);
        if (entry.isDirectory()) {
          results.push(...scanDir(fullPath));
        } else if (/\.(tsx?)$/.test(entry.name) && !entry.name.includes('.test.')) {
          const content = fs.readFileSync(fullPath, 'utf-8');
          const lines = content.split('\n');
          for (let i = 0; i < lines.length; i++) {
            const line = lines[i]?.trim() ?? '';
            if (line.startsWith('//') || line.startsWith('*')) continue;
            if (/\bconsole\.(log|error|warn|debug|info)\b/.test(line)) {
              results.push(`${fullPath}:${i + 1}`);
            }
          }
        }
      }
      return results;
    }

    const violations = scanDir(srcDir);
    expect(violations).toEqual([]);
  });

  it('5. Acceptance Criterion 2: Every primary view includes an h1 heading for accessible landmarks', () => {
    const views = [
      path.resolve(srcDir, 'features/chat/ChatView.tsx'),
      path.resolve(srcDir, 'features/library/LibraryView.tsx'),
      path.resolve(srcDir, 'features/system/SystemView.tsx'),
      path.resolve(srcDir, 'features/settings/SettingsView.tsx'),
      path.resolve(srcDir, 'features/extensions/ExtensionsView.tsx'),
    ];

    for (const viewPath of views) {
      expect(fs.existsSync(viewPath)).toBe(true);
      const content = fs.readFileSync(viewPath, 'utf-8');
      expect(content).toMatch(/<h1\b/);
    }
  });

  it('6. Acceptance Criterion 5: Dev Gallery is completely tree-shaken from production build', () => {
    const distDir = path.resolve(rootDir, 'dist/assets');
    if (fs.existsSync(distDir)) {
      const distFiles = fs.readdirSync(distDir);
      const galleryFiles = distFiles.filter((f: string) => /Gallery/i.test(f));
      expect(galleryFiles).toEqual([]);
    }
  });
});

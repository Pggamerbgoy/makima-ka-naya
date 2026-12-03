// @vitest-environment jsdom
import { cleanup, render, screen, fireEvent } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import type { Artifact } from '../../../protocol/types';
import { HtmlViewer } from '../viewers/HtmlViewer';

afterEach(() => {
  cleanup();
});

describe('HtmlViewer', () => {
  const artifact: Artifact = {
    id: 'art-html-1',
    kind: 'html',
    title: 'Dashboard Widget',
    content: '<div id="test">Hello World</div>',
    downloadable: true,
  };

  it('renders strictly within a sandboxed iframe with sandbox="" by default', () => {
    const { container } = render(<HtmlViewer artifact={artifact} />);
    const iframe = container.querySelector('iframe');
    expect(iframe).not.toBeNull();
    expect(iframe?.getAttribute('sandbox')).toBe('');
    expect(iframe?.getAttribute('srcdoc')).toBe('<div id="test">Hello World</div>');
    expect(iframe?.getAttribute('referrerpolicy')).toBe('no-referrer');
  });

  it('adds allow-scripts ONLY when Run scripts toggle is enabled', () => {
    const { container } = render(<HtmlViewer artifact={artifact} />);

    const toggle = screen.getByRole('switch', { name: /run scripts/i });
    expect(toggle.getAttribute('aria-checked')).toBe('false');

    fireEvent.click(toggle);
    expect(toggle.getAttribute('aria-checked')).toBe('true');

    const iframe = container.querySelector('iframe');
    expect(iframe?.getAttribute('sandbox')).toBe('allow-scripts');
  });

  it('ensures allow-same-origin NEVER appears in the rendered sandbox attribute', () => {
    const { container } = render(<HtmlViewer artifact={artifact} />);

    const iframeBefore = container.querySelector('iframe');
    expect(iframeBefore?.getAttribute('sandbox')).not.toContain('allow-same-origin');

    const toggle = screen.getByRole('switch', { name: /run scripts/i });
    fireEvent.click(toggle);

    const iframeAfter = container.querySelector('iframe');
    const sandboxVal = iframeAfter?.getAttribute('sandbox') || '';
    expect(sandboxVal).not.toContain('allow-same-origin');
    expect(sandboxVal).toBe('allow-scripts');
  });
});

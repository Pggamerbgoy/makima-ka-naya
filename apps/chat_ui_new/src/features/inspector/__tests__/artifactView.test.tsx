// @vitest-environment jsdom
import { cleanup, render, screen, fireEvent } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import type { SessionMessage } from '../../../protocol/types';
import { useArtifacts } from '../../../state/artifacts';
import { useUi } from '../../../state/ui';
import { ArtifactView } from '../ArtifactView';

afterEach(() => {
  cleanup();
});

beforeEach(() => {
  useArtifacts.getState().clear();
  useUi.getState().setSelectedMessage(null);
});

describe('ArtifactView', () => {
  it('truncates content over 200 KB and offers "Show all" action (AC 4)', () => {
    // 250 KB string
    const largeContent = 'A'.repeat(250 * 1024);
    const msg: SessionMessage = {
      id: 'msg-large',
      role: 'assistant',
      content: 'Here is a large snippet',
      metadata: {
        artifacts: [
          {
            id: 'art-large',
            kind: 'code',
            title: 'Large Code',
            content: largeContent,
          },
        ],
      },
      created_at: 1000,
    };

    useUi.getState().setSelectedMessage(msg);

    render(<ArtifactView />);
    expect(screen.getByText(/content truncated to 200 kb/i)).not.toBeNull();

    const showAllBtn = screen.getByRole('button', { name: /show all/i });
    expect(showAllBtn).not.toBeNull();

    fireEvent.click(showAllBtn);
    expect(screen.getByText(/displaying full content \(over 200 kb\)/i)).not.toBeNull();
  });

  it('renders tab strip for multiple artifacts', () => {
    const msg: SessionMessage = {
      id: 'msg-multi',
      role: 'assistant',
      content: 'Multiple artifacts',
      metadata: {
        artifacts: [
          { id: 'art-1', kind: 'code', title: 'First Artifact', content: 'code 1' },
          { id: 'art-2', kind: 'markdown', title: 'Second Artifact', content: 'md 2' },
        ],
      },
      created_at: 1000,
    };

    useUi.getState().setSelectedMessage(msg);

    render(<ArtifactView />);
    expect(screen.getByRole('tab', { name: /first artifact/i })).not.toBeNull();
    expect(screen.getByRole('tab', { name: /second artifact/i })).not.toBeNull();
  });

  it('shows Edit in canvas only for markdown, code, and html artifacts', () => {
    useUi.getState().setSelectedMessage({
      id: 'msg-code',
      role: 'assistant',
      content: 'Code snippet',
      metadata: {
        artifacts: [{ id: 'art-c', kind: 'code', title: 'app.ts', content: 'export const x = 1;' }],
      },
      created_at: 1000,
    });
    const { rerender } = render(<ArtifactView />);
    expect(screen.getByRole('button', { name: /edit in canvas/i })).not.toBeNull();

    useUi.getState().setSelectedMessage({
      id: 'msg-json',
      role: 'assistant',
      content: 'JSON blob',
      metadata: {
        artifacts: [{ id: 'art-j', kind: 'json', title: 'data.json', content: '{"a":1}' }],
      },
      created_at: 1000,
    });
    rerender(<ArtifactView />);
    expect(screen.queryByRole('button', { name: /edit in canvas/i })).toBeNull();
  });

  it('shows empty state when no artifacts are selected or present', () => {
    render(<ArtifactView />);
    expect(screen.getByText(/no artifacts selected/i)).not.toBeNull();
  });
});

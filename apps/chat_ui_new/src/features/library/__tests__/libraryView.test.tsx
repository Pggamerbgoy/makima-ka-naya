// @vitest-environment jsdom
import { cleanup, render, screen, fireEvent } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import type { Artifact } from '../../../protocol/types';
import { useArtifacts } from '../../../state/artifacts';
import { LibraryView } from '../LibraryView';

afterEach(() => {
  cleanup();
});

beforeEach(() => {
  useArtifacts.getState().clear();
});

describe('LibraryView', () => {
  it('shows a concise, actionable empty state', () => {
    render(<LibraryView />);
    expect(screen.getByText('No artifacts yet')).not.toBeNull();
    expect(screen.getByText(/create code, notes, charts, or files in a chat/i)).not.toBeNull();
    expect(screen.getByText(/after a reload, only artifacts detectable from chat content may return/i)).not.toBeNull();
  });

  it('renders artifacts in grid mode and allows toggling to list mode', () => {
    const art: Artifact = {
      id: 'art-lib-1',
      kind: 'code',
      title: 'Utility Script',
      content: 'console.log("hello")',
      downloadable: true,
    };
    useArtifacts.getState().addArtifacts([art]);

    render(<LibraryView />);
    expect(screen.getByText('Utility Script')).not.toBeNull();

    const listToggleBtn = screen.getByRole('button', { name: /list view/i });
    fireEvent.click(listToggleBtn);
    expect(useArtifacts.getState().viewMode).toBe('list');
  });

  it('filters artifacts by search query', () => {
    const art1: Artifact = {
      id: 'art-lib-1',
      kind: 'code',
      title: 'Parser Helper',
      content: 'function parse() {}',
    };
    const art2: Artifact = {
      id: 'art-lib-2',
      kind: 'markdown',
      title: 'Architecture Overview',
      content: '# Architecture',
    };
    useArtifacts.getState().addArtifacts([art1, art2]);

    render(<LibraryView />);
    expect(screen.getByText('Parser Helper')).not.toBeNull();
    expect(screen.getByText('Architecture Overview')).not.toBeNull();

    const searchInput = screen.getByPlaceholderText(/search artifacts/i);
    fireEvent.change(searchInput, { target: { value: 'Parser' } });

    expect(screen.getByText('Parser Helper')).not.toBeNull();
    expect(screen.queryByText('Architecture Overview')).toBeNull();
  });

  it('distinguishes no filter matches and clears filters in one action', () => {
    const art: Artifact = {
      id: 'art-lib-filter',
      kind: 'code',
      title: 'Parser Helper',
      content: 'function parse() {}',
    };
    useArtifacts.getState().addArtifacts([art]);

    render(<LibraryView />);
    fireEvent.change(screen.getByRole('textbox', { name: /search artifacts/i }), {
      target: { value: 'missing item' },
    });

    expect(screen.getByText('No artifacts match these filters')).not.toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /clear filters/i }));
    expect(screen.getByText('Parser Helper')).not.toBeNull();
    expect(useArtifacts.getState().searchQuery).toBe('');
    expect(useArtifacts.getState().kindFilter).toBe('all');
    expect(useArtifacts.getState().sessionFilter).toBe('all');
  });
});

// @vitest-environment jsdom
import { afterEach, describe, expect, it } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { InspectorPanel } from '../InspectorPanel';
import { useUi } from '../../../state/ui';

afterEach(() => {
  cleanup();
  useUi.setState({ inspectorTab: 'trace' });
});

describe('InspectorPanel', () => {
  it('switches tabs with arrow keys and keeps tab and panel relationships valid', () => {
    render(<InspectorPanel />);
    const traceTab = screen.getByRole('tab', { name: 'Trace' });
    const artifactsTab = screen.getByRole('tab', { name: 'Artifacts' });
    traceTab.focus();
    fireEvent.keyDown(traceTab, { key: 'ArrowRight' });

    expect(artifactsTab.getAttribute('aria-selected')).toBe('true');
    expect(document.activeElement).toBe(artifactsTab);
    expect(artifactsTab.getAttribute('aria-controls')).toBe('inspector-panel');
    expect(screen.getByRole('tabpanel').getAttribute('aria-labelledby')).toBe('inspector-tab-artifacts');
  });
});

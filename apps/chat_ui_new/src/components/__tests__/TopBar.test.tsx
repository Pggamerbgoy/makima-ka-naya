// @vitest-environment jsdom
import { afterEach, describe, expect, it } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { TopBar } from '../TopBar';
import { useUi } from '../../state/ui';

afterEach(() => {
  cleanup();
  useUi.setState({ view: 'chat' });
});

describe('TopBar', () => {
  it('keeps icon-only mobile navigation named and exposes its tooltips', () => {
    render(<TopBar />);
    const settings = screen.getByRole('button', { name: 'Settings' });
    expect(settings.getAttribute('title')).toBe('Settings');
    expect(settings.className).toContain('h-11');
    fireEvent.click(settings);
    expect(useUi.getState().view).toBe('settings');
  });
});

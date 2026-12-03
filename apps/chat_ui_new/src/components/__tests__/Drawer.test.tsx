// @vitest-environment jsdom
import { afterEach, describe, expect, it } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { Drawer } from '../Drawer';

afterEach(cleanup);

describe('Drawer', () => {
  it('makes closed drawer content unavailable to assistive technology and keyboard focus', () => {
    render(<Drawer open={false} onClose={() => {}} title="Navigation"><button>Hidden action</button></Drawer>);
    const dialog = screen.getByRole('dialog', { hidden: true });
    expect(dialog.getAttribute('aria-hidden')).toBe('true');
    expect(dialog.hasAttribute('inert')).toBe(true);
  });

  it('keeps keyboard focus inside the open drawer when focus escapes', () => {
    render(
      <>
        <button>Outside action</button>
        <Drawer open onClose={() => {}} title="Navigation"><button>Drawer action</button></Drawer>
      </>,
    );
    const outside = screen.getByRole('button', { name: 'Outside action' });
    const lastDrawerAction = screen.getByRole('button', { name: 'Drawer action' });
    outside.focus();

    const event = new KeyboardEvent('keydown', { key: 'Tab', shiftKey: true, bubbles: true, cancelable: true });
    document.dispatchEvent(event);

    expect(event.defaultPrevented).toBe(true);
    expect(document.activeElement).toBe(lastDrawerAction);
  });
});

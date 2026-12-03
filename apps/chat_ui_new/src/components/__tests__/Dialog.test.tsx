// @vitest-environment jsdom
import { useState } from 'react';
import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, fireEvent, cleanup } from '@testing-library/react';
import { Dialog } from '../Dialog';

afterEach(() => {
  cleanup();
});

describe('Dialog', () => {
  it('renders when open', () => {
    render(
      <Dialog open onClose={() => {}} title="Test Dialog">
        Content
      </Dialog>,
    );
    expect(screen.getByRole('dialog')).toBeTruthy();
    expect(screen.getByText('Test Dialog')).toBeTruthy();
  });

  it('calls onClose when Escape is pressed', () => {
    const onClose = vi.fn();
    render(
      <Dialog open onClose={onClose} title="Test">
        Content
      </Dialog>,
    );
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(onClose).toHaveBeenCalled();
  });

  it('does not render when closed', () => {
    render(
      <Dialog open={false} onClose={() => {}} title="Hidden">
        Hidden content
      </Dialog>,
    );
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('has aria-modal and aria-labelledby', () => {
    render(
      <Dialog open onClose={() => {}} title="Accessible">
        Content
      </Dialog>,
    );
    const dialog = screen.getByRole('dialog');
    expect(dialog.getAttribute('aria-modal')).toBe('true');
    expect(dialog.getAttribute('aria-labelledby')).toBeTruthy();
  });

  it('preserves focus inside input when parent re-renders with a fresh inline onClose', () => {
    function ParentWithInput() {
      const [val, setVal] = useState('');
      return (
        <Dialog open onClose={() => {}} title="Typing Test">
          <input aria-label="Dialog Field" value={val} onChange={(e) => setVal(e.target.value)} />
        </Dialog>
      );
    }

    render(<ParentWithInput />);
    const input = screen.getByLabelText('Dialog Field');
    input.focus();
    expect(document.activeElement).toBe(input);

    fireEvent.change(input, { target: { value: 'hello' } });
    expect(document.activeElement).toBe(input);
  });
});

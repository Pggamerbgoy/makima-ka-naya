// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { Input } from '../Input';
import { Select } from '../Select';
import { Slider } from '../Slider';
import { Switch } from '../Switch';
import { Textarea } from '../Textarea';

afterEach(cleanup);

describe('form controls', () => {
  it('keeps provided IDs and connects hints and errors to their controls', () => {
    const { rerender } = render(<Input id="email" label="Email" hint="Use your work address" />);
    const input = screen.getByLabelText('Email');
    expect(input.id).toBe('email');
    expect(input.getAttribute('aria-describedby')).toBe('email-description');

    rerender(<Input id="email" label="Email" error="Email is required" />);
    expect(input.getAttribute('aria-invalid')).toBe('true');
    expect(input.getAttribute('aria-describedby')).toBe('email-description');
    expect(screen.getByRole('alert').id).toBe('email-description');
  });

  it('connects select and textarea errors to their controls', () => {
    render(
      <>
        <Select id="mode" label="Mode" options={[{ value: 'fast', label: 'Fast' }]} error="Choose a mode" />
        <Textarea id="prompt" label="Prompt" hint="Keep it clear" />
      </>,
    );
    expect(screen.getByLabelText('Mode').getAttribute('aria-describedby')).toBe('mode-description');
    expect(screen.getByLabelText('Prompt').getAttribute('aria-describedby')).toBe('prompt-description');
  });

  it('exposes the visible switch label as its accessible name', () => {
    render(<Switch checked={false} onChange={() => {}} label="Enable voice" />);
    expect(screen.getByRole('switch', { name: 'Enable voice' })).toBeTruthy();
  });

  it('snaps numeric entry to the configured step on blur', () => {
    const onChange = vi.fn();
    render(<Slider value={0.5} min={0.5} max={2} step={0.1} onChange={onChange} label="Speed" />);
    const input = screen.getByRole('spinbutton', { name: 'Speed numeric value' });
    fireEvent.change(input, { target: { value: '1.26' } });
    fireEvent.blur(input);
    expect(onChange).toHaveBeenLastCalledWith(1.3);
    expect((input as HTMLInputElement).value).toBe('1.3');
  });
});

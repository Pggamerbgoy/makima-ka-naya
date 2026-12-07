// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { api } from '../../../protocol/api';
import { Composer } from '../Composer';

vi.mock('../../../protocol/api', () => ({
  api: { status: vi.fn() },
}));

afterEach(cleanup);

describe('Composer', () => {
  it('keeps the draft when the UI rejects a send because the offline queue is full', async () => {
    vi.mocked(api.status).mockResolvedValue({ providers: { backends: {} } } as never);
    const onSend = vi.fn().mockResolvedValue(false);
    render(<Composer sessionId="session-1" onSend={onSend} />);
    const input = screen.getByRole('textbox', { name: 'Message NEURIX AI' });
    fireEvent.change(input, { target: { value: 'Please keep this draft' } });
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));

    await vi.waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect((input as HTMLTextAreaElement).value).toBe('Please keep this draft');
  });
});

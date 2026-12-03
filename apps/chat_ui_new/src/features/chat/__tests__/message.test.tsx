// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { Message } from '../Message';
import type { SessionMessage } from '../../../protocol/types';

afterEach(cleanup);

describe('Message', () => {
  it('offers retry for a failed request and passes the failure notice to its handler', () => {
    const onRetry = vi.fn();
    const message: SessionMessage = {
      id: 'failed-run',
      role: 'system',
      content: 'The run failed: provider unavailable',
      metadata: { error: 'provider unavailable' },
      created_at: 1700000000,
    };
    render(<Message message={message} onRegenerate={onRetry} />);
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(onRetry).toHaveBeenCalledWith(message);
  });
});

// @vitest-environment jsdom
import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, fireEvent, cleanup } from '@testing-library/react';
import {
  ApprovalCard,
  calculateRemainingSeconds,
  type PermissionRequestEvent,
} from '../ApprovalCard';
import { connection } from '../../../state/connection';

vi.mock('../../../state/connection', () => ({
  connection: {
    sendFrame: vi.fn(),
  },
}));

afterEach(() => {
  cleanup();
  vi.clearAllTimers();
});

describe('ApprovalCard Countdown Logic (Acceptance Criterion 1)', () => {
  it('calculates remaining seconds correctly and never returns negative', () => {
    const receivedAt = 1_000_000;

    // After 30 seconds
    expect(calculateRemainingSeconds(receivedAt, receivedAt + 30_000, 120)).toBe(90);

    // After 120 seconds
    expect(calculateRemainingSeconds(receivedAt, receivedAt + 120_000, 120)).toBe(0);

    // After 200 seconds (overdue) -> guaranteed never negative
    expect(calculateRemainingSeconds(receivedAt, receivedAt + 200_000, 120)).toBe(0);

    // After 10 days overdue -> still 0
    expect(calculateRemainingSeconds(receivedAt, receivedAt + 864_000_000, 120)).toBe(0);
  });
});

describe('ApprovalCard Interaction & Accessibility', () => {
  const sampleRequest: PermissionRequestEvent = {
    type: 'permission_request',
    permission_id: 'perm-999',
    call_id: 'call-888',
    tool: 'execute_command',
    arguments: { command: 'rm -rf /tmp/data' },
    risk_level: 'high',
    reason: 'Deleting temporary directory',
  };

  it('focuses the Deny button initially when risk_level is high (Acceptance Criterion 2)', () => {
    render(<ApprovalCard request={sampleRequest} />);
    const denyBtn = screen.getByRole('button', { name: /deny/i });
    expect(document.activeElement).toBe(denyBtn);
  });

  it('locks after Allow/Deny and cannot send a second response (Acceptance Criterion 3)', () => {
    render(<ApprovalCard request={sampleRequest} />);

    const allowBtn = screen.getByRole('button', { name: /allow/i });
    fireEvent.click(allowBtn);

    expect(connection.sendFrame).toHaveBeenCalledTimes(1);
    expect(connection.sendFrame).toHaveBeenCalledWith({
      type: 'permission_response',
      permission_id: 'perm-999',
      allowed: true,
    });

    // Buttons are replaced by the decision confirmation status
    expect(screen.queryByRole('button', { name: /allow/i })).toBeNull();
    expect(screen.queryByRole('button', { name: /deny/i })).toBeNull();
    expect(screen.getByText(/Decision recorded: Allowed/i)).toBeTruthy();
  });
});

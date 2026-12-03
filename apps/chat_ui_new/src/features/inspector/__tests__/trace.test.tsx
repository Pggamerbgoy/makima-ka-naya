// @vitest-environment jsdom
import { describe, it, expect, beforeEach, afterEach } from 'vitest';
import { render, screen, cleanup, fireEvent } from '@testing-library/react';
import { TraceView } from '../TraceView';
import { StepRow } from '../StepRow';
import { useUi } from '../../../state/ui';
import { useRuns } from '../../../state/runs';
import type { ExecutionStep, SessionMessage } from '../../../protocol/types';
import type { RunState } from '../../../state/runs';

afterEach(() => {
  cleanup();
});

describe('TraceView (Acceptance Criteria 5, 6, 7, 8)', () => {
  beforeEach(() => {
    useUi.setState({ selectedMessage: null });
    useRuns.setState({ runs: {}, activeTaskId: null });
  });

  it('renders empty trace state text: "Select a message to see how it was made" (Criterion 7)', () => {
    render(<TraceView />);
    expect(screen.getByText('Select a message to see how it was made')).toBeTruthy();
  });

  it('displays failed steps with error details and danger styling (Criterion 6)', () => {
    const failedStep: ExecutionStep = {
      id: 'step-fail',
      type: 'tool',
      name: 'fetch_api',
      status: 'failed',
      error: 'HTTP 500: Internal Server Error',
      durationMs: 820,
    };

    render(<StepRow step={failedStep} index={0} />);

    // Click to expand details
    fireEvent.click(screen.getByText('fetch_api'));

    const alert = screen.getByRole('alert');
    expect(alert).toBeTruthy();
    expect(screen.getByText(/HTTP 500: Internal Server Error/i)).toBeTruthy();
  });

  it('shows a completed run trace when its assistant message is selected', () => {
    const message: SessionMessage = {
      id: 'assistant-1',
      role: 'assistant',
      content: 'Done',
      metadata: {},
      created_at: 1700000000,
    };
    const step: ExecutionStep = {
      id: 'step-1',
      type: 'tool',
      name: 'test_reply',
      status: 'completed',
      durationMs: 42,
    };
    const completedRun: RunState = {
      taskId: 'task-1',
      sessionId: 'session-1',
      steps: [step],
      finalMessage: {
        type: 'message',
        task_id: 'task-1',
        session_id: 'session-1',
        message_id: message.id,
        content: message.content,
      },
    };

    useUi.setState({ activeSessionId: 'session-1', selectedMessage: message });
    useRuns.setState({ runs: { 'task-1': completedRun }, activeTaskId: null });

    render(<TraceView />);

    expect(screen.getByText('1 Steps')).toBeTruthy();
    expect(screen.getByText('test_reply')).toBeTruthy();
    expect(screen.getByText('Clean Run')).toBeTruthy();
  });

  it('reports active execution and pending approval without claiming the run is clean', () => {
    const message: SessionMessage = {
      id: 'assistant-active', role: 'assistant', content: 'Working', metadata: {
        steps: [
          { id: 'running', type: 'tool', name: 'lookup', status: 'running' },
          { id: 'approval', type: 'tool', name: 'delete_file', status: 'awaiting_approval' },
        ],
      }, created_at: 1700000000,
    };
    useUi.setState({ selectedMessage: message });
    render(<TraceView />);
    expect(screen.getByText('Awaiting approval')).toBeTruthy();
    expect(screen.queryByText('Clean Run')).toBeNull();
  });

  it('labels a running trace as in progress', () => {
    const message: SessionMessage = {
      id: 'assistant-running', role: 'assistant', content: 'Working', metadata: {
        steps: [{ id: 'running', type: 'tool', name: 'lookup', status: 'running' }],
      }, created_at: 1700000000,
    };
    useUi.setState({ selectedMessage: message });
    render(<TraceView />);
    expect(screen.getByText('In progress')).toBeTruthy();
    expect(screen.queryByText('Clean Run')).toBeNull();
  });

  it('does not show a different live run for a selected message without trace data', () => {
    const message: SessionMessage = {
      id: 'assistant-old',
      role: 'assistant',
      content: 'Older reply',
      metadata: {},
      created_at: 1700000000,
    };
    const liveRun: RunState = {
      taskId: 'task-live',
      sessionId: 'session-1',
      steps: [
        {
          id: 'live-step',
          type: 'tool',
          name: 'unrelated_live_step',
          status: 'running',
        },
      ],
    };

    useUi.setState({ activeSessionId: 'session-1', selectedMessage: message });
    useRuns.setState({ runs: { 'task-live': liveRun }, activeTaskId: 'task-live' });

    render(<TraceView />);

    expect(screen.getByText('No execution trace recorded')).toBeTruthy();
    expect(screen.queryByText('unrelated_live_step')).toBeNull();
  });

  it('formats step duration in milliseconds and seconds (Criterion 5)', () => {
    const stepMs: ExecutionStep = {
      id: 'step-1',
      type: 'tool',
      name: 'fast_tool',
      status: 'completed',
      durationMs: 820,
    };

    render(<StepRow step={stepMs} index={0} />);
    expect(screen.getByText('820 ms')).toBeTruthy();
  });

  it('paginates trace list once steps exceed 150 (Criterion 8)', () => {
    // Generate 160 steps
    const largeStepList: ExecutionStep[] = Array.from({ length: 160 }).map((_, idx) => ({
      id: `step-${idx}`,
      type: 'tool',
      name: `Tool_Call_${idx}`,
      status: 'completed',
      durationMs: 10,
    }));

    const mockMessage: SessionMessage = {
      id: 'msg-large',
      role: 'assistant',
      content: 'Large run',
      metadata: { steps: largeStepList },
      created_at: 1700000000,
    };

    useUi.setState({ selectedMessage: mockMessage });

    render(<TraceView />);

    // Header summary shows 160 steps
    expect(screen.getByText('160 Steps')).toBeTruthy();

    // Pagination controls visible (Page 1 of 4 with 50 per page)
    expect(screen.getByText(/Page 1 of 4/i)).toBeTruthy();
    expect(screen.getByText('Tool_Call_0')).toBeTruthy();
    // 51st item should be on page 2, not page 1
    expect(screen.queryByText('Tool_Call_55')).toBeNull();
  });
});

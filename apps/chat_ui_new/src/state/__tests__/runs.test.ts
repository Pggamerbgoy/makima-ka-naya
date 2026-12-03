// @vitest-environment jsdom
import { describe, it, expect, beforeEach } from 'vitest';
import { runReducer, useRuns, type RunState } from '../runs';
import type { ServerEvent } from '../../protocol/events';

beforeEach(() => {
  useRuns.setState({ activeTaskId: null, runs: {} });
});

describe('runReducer', () => {
  const initialRun: RunState = {
    taskId: 'task-1',
    sessionId: 'sess-1',
    steps: [],
  };

  it('handles status event and appends status step', () => {
    const event: ServerEvent = {
      type: 'status',
      task_id: 'task-1',
      stage: 'planning',
      turn: 1,
    };

    const next = runReducer(initialRun, event);
    expect(next?.statusStage).toBe('planning');
    expect(next?.steps.length).toBe(1);
    expect(next?.steps[0]?.type).toBe('status');
    expect(next?.steps[0]?.stage).toBe('planning');
  });

  it('marks the completed status event as completed', () => {
    const next = runReducer(initialRun, {
      type: 'status',
      task_id: 'task-1',
      stage: 'completed',
    });

    expect(next?.steps[0]?.status).toBe('completed');
  });

  it('handles thought event and appends thought step', () => {
    const event: ServerEvent = {
      type: 'thought',
      task_id: 'task-1',
      content: 'Thinking about the architecture...',
      turn: 1,
    };

    const next = runReducer(initialRun, event);
    expect(next?.thought).toBe('Thinking about the architecture...');
    expect(next?.steps.length).toBe(1);
    expect(next?.steps[0]?.type).toBe('thought');
  });

  it('handles tool_call event and appends running tool step', () => {
    const event: ServerEvent = {
      type: 'tool_call',
      task_id: 'task-1',
      id: 'call-1',
      name: 'read_file',
      arguments: { path: '/tmp/test.txt' },
    };

    const next = runReducer(initialRun, event);
    expect(next?.tool).toBe('read_file');
    expect(next?.steps.length).toBe(1);
    expect(next?.steps[0]?.status).toBe('running');
    expect(next?.steps[0]?.name).toBe('read_file');
  });

  it('handles tool_result event and updates existing tool step', () => {
    const callEvent: ServerEvent = {
      type: 'tool_call',
      task_id: 'task-1',
      id: 'call-1',
      name: 'read_file',
      arguments: {},
    };
    const stateWithCall = runReducer(initialRun, callEvent);

    const resultEvent: ServerEvent = {
      type: 'tool_result',
      task_id: 'task-1',
      id: 'call-1',
      name: 'read_file',
      result: 'file contents',
      duration_ms: 120,
    };

    const next = runReducer(stateWithCall, resultEvent);
    expect(next?.steps.length).toBe(1);
    expect(next?.steps[0]?.status).toBe('completed');
    expect(next?.steps[0]?.result).toBe('file contents');
    expect(next?.steps[0]?.durationMs).toBe(120);
  });

  it('handles permission_request event and marks step awaiting_approval', () => {
    const event: ServerEvent = {
      type: 'permission_request',
      task_id: 'task-1',
      permission_id: 'perm-1',
      call_id: 'call-perm-1',
      tool: 'delete_file',
      arguments: { file: 'secrets.env' },
    };

    const next = runReducer(initialRun, event);
    expect(next?.permissionRequest?.permission_id).toBe('perm-1');
    expect(next?.steps.length).toBe(1);
    expect(next?.steps[0]?.status).toBe('awaiting_approval');
  });

  it('handles message event with final content', () => {
    const activeRun: RunState = {
      ...initialRun,
      steps: [
        { id: 'planning', type: 'status', stage: 'planning', status: 'running' },
        { id: 'tool', type: 'tool', name: 'read_file', status: 'completed' },
      ],
    };
    const event: ServerEvent = {
      type: 'message',
      task_id: 'task-1',
      content: 'Here is your final answer.',
      model: 'gemini-2.5-flash',
    };

    const next = runReducer(activeRun, event);
    expect(next?.finalMessage?.content).toBe('Here is your final answer.');
    expect(next?.steps.map((step) => step.status)).toEqual(['completed', 'completed']);
  });

  it('handles error event', () => {
    const event: ServerEvent = {
      type: 'error',
      task_id: 'task-1',
      message: 'Connection timeout to LLM provider',
    };

    const next = runReducer(initialRun, event);
    expect(next?.error).toBe('Connection timeout to LLM provider');
  });

  it('handles task_cancelled event', () => {
    const event: ServerEvent = {
      type: 'task_cancelled',
      task_id: 'task-1',
      reason: 'Cancelled by user',
    };

    const next = runReducer(initialRun, event);
    expect(next?.cancelled).toBe(true);
  });

  it('handles chunk event defensively', () => {
    const chunk1: ServerEvent = {
      type: 'chunk',
      task_id: 'task-1',
      delta: 'Hello ',
    };
    const chunk2: ServerEvent = {
      type: 'chunk',
      task_id: 'task-1',
      delta: 'world!',
    };

    const step1 = runReducer(initialRun, chunk1);
    const step2 = runReducer(step1, chunk2);
    expect(step2?.delta).toBe('Hello world!');
  });

  it('safely ignores unknown event types without mutating state', () => {
    const unknownEvent = {
      type: 'custom_future_event',
      task_id: 'task-1',
    } as unknown as ServerEvent;

    const next = runReducer(initialRun, unknownEvent);
    expect(next).toEqual(initialRun);
  });

  it('updates existing tool_call step in-place on permission_request instead of duplicating call_id', () => {
    const callEvent: ServerEvent = {
      type: 'tool_call',
      task_id: 'task-1',
      id: 'call-shared',
      name: 'run_bash',
      arguments: { command: 'rm -rf temp' },
    };
    const withCall = runReducer(initialRun, callEvent);

    const permEvent: ServerEvent = {
      type: 'permission_request',
      task_id: 'task-1',
      permission_id: 'perm-1',
      call_id: 'call-shared',
      tool: 'run_bash',
      arguments: { command: 'rm -rf temp' },
      risk_level: 'high',
    };
    const next = runReducer(withCall, permEvent);
    expect(next?.steps).toHaveLength(1);
    expect(next?.steps[0]?.id).toBe('call-shared');
    expect(next?.steps[0]?.status).toBe('awaiting_approval');
    expect(next?.steps[0]?.permission_id).toBe('perm-1');
  });

  it('marks tool_result errors ([TOOL_FAILED...] or { success: false }) as failed', () => {
    const callEvent: ServerEvent = {
      type: 'tool_call',
      task_id: 'task-1',
      id: 'call-fail',
      name: 'run_bash',
      arguments: {},
    };
    const withCall = runReducer(initialRun, callEvent);

    const failedStrResult: ServerEvent = {
      type: 'tool_result',
      task_id: 'task-1',
      id: 'call-fail',
      name: 'run_bash',
      result: '[TOOL_FAILED: permission denied]',
      duration_ms: 42,
    };
    const afterStr = runReducer(withCall, failedStrResult);
    expect(afterStr?.steps[0]?.status).toBe('failed');
    expect(afterStr?.steps[0]?.error).toContain('[TOOL_FAILED');

    const failedObjResult: ServerEvent = {
      type: 'tool_result',
      task_id: 'task-1',
      id: 'call-obj',
      name: 'write_file',
      result: { success: false, error: 'Disk full' },
      duration_ms: 15,
    };
    const afterObj = runReducer(initialRun, failedObjResult);
    expect(afterObj?.steps[0]?.status).toBe('failed');
    expect(afterObj?.steps[0]?.error).toBe('Disk full');
  });

  it('marks an active run as reconnectedUnknown cleanly via markRunUnknown', () => {
    useRuns.getState().setActiveTaskId('task-9', 'sess-9');
    useRuns.getState().markRunUnknown('task-9');

    const state = useRuns.getState();
    expect(state.activeTaskId).toBe('task-9');
    expect(state.runs['task-9']?.reconnectedUnknown).toBe(true);
  });
});

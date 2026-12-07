/**
 * Run state reducer and store for tracking in-flight and completed tasks.
 * Spec: UI_SPEC.md 6.2, 6.4, 7.
 * Pure reducer mapping ServerEvent into RunState keyed by task_id.
 */
import { create } from 'zustand';
import type { ServerEvent } from '../protocol/events';
import { isRecord } from '../protocol/guards';
import type { ExecutionStep } from '../protocol/types';
import { connection } from './connection';

export interface RunState {
  taskId: string;
  sessionId?: string;
  parentMessageId?: string;
  statusStage?: string;
  tool?: string;
  steps: ExecutionStep[];
  thought?: string;
  finalMessage?: Extract<ServerEvent, { type: 'message' }>;
  error?: string;
  cancelled?: boolean;
  reconnectedUnknown?: boolean;
  permissionRequest?: Extract<ServerEvent, { type: 'permission_request' }>;
  delta?: string;
}

let stepSeq = 0;

function isToolResultError(result: unknown): { isError: boolean; errorText?: string } {
  if (
    typeof result === 'string' &&
    /^\[(TOOL_FAILED|TOOL_DISABLED|TOOL_PERMISSION_DENIED|TOOL_APPROVAL_DENIED|GUARDRAIL_BLOCKED|IDEMPOTENCY_CONFLICT)/.test(
      result,
    )
  ) {
    return { isError: true, errorText: result.slice(0, 120) };
  }
  if (isRecord(result) && (result.success === false || result.error)) {
    const rawErr = result.error ? String(result.error) : 'failed';
    return { isError: true, errorText: rawErr.slice(0, 120) };
  }
  return { isError: false };
}

export function runReducer(state: RunState | undefined, event: ServerEvent): RunState | undefined {
  const taskId = ('task_id' in event && event.task_id) || state?.taskId || '';
  if (!taskId && event.type !== 'pong') return state;

  const current: RunState = state ?? {
    taskId,
    sessionId: 'session_id' in event ? event.session_id : undefined,
    parentMessageId: undefined,
    steps: [],
  };

  switch (event.type) {
    case 'status': {
      stepSeq += 1;
      const stepId = `status-${event.turn ?? 0}-${stepSeq}`;
      const statusStep: ExecutionStep = {
        id: stepId,
        type: 'status',
        stage: event.stage,
        status:
          event.stage === 'error'
            ? 'failed'
            : event.stage === 'completed' || current.finalMessage
              ? 'completed'
              : 'running',
        error: event.error,
        timestamp: Date.now(),
        durationMs: event.latency_ms,
      };

      return {
        ...current,
        statusStage: event.stage,
        tool: event.tool,
        reconnectedUnknown: false,
        steps: [...current.steps, statusStep],
      };
    }

    case 'thought': {
      stepSeq += 1;
      const thoughtStep: ExecutionStep = {
        id: `thought-${event.turn}-${stepSeq}`,
        type: 'thought',
        arguments: event.content,
        status: 'completed',
        timestamp: Date.now(),
      };

      return {
        ...current,
        thought: event.content,
        reconnectedUnknown: false,
        steps: [...current.steps, thoughtStep],
      };
    }

    case 'tool_call': {
      const toolStep: ExecutionStep = {
        id: event.id,
        type: 'tool',
        name: event.name,
        arguments: event.arguments,
        status: 'running',
        timestamp: Date.now(),
      };

      return {
        ...current,
        tool: event.name,
        reconnectedUnknown: false,
        steps: [...current.steps, toolStep],
      };
    }

    case 'tool_result': {
      const { isError, errorText } = isToolResultError(event.result);
      const nextStatus = isError ? ('failed' as const) : ('completed' as const);
      const existingIdx = current.steps.findIndex((s) => s.id === event.id);
      let updatedSteps: ExecutionStep[];

      if (existingIdx >= 0) {
        updatedSteps = current.steps.map((s, idx) =>
          idx === existingIdx
            ? {
                ...s,
                result: event.result,
                status: nextStatus,
                error: errorText ?? s.error,
                durationMs: event.duration_ms,
              }
            : s,
        );
      } else {
        updatedSteps = [
          ...current.steps,
          {
            id: event.id,
            type: 'tool',
            name: event.name,
            result: event.result,
            status: nextStatus,
            error: errorText,
            durationMs: event.duration_ms,
            timestamp: Date.now(),
          },
        ];
      }

      return {
        ...current,
        reconnectedUnknown: false,
        steps: updatedSteps,
      };
    }

    case 'permission_request': {
      const existingIdx = current.steps.findIndex((s) => s.id === event.call_id);
      const updatedSteps =
        existingIdx >= 0
          ? current.steps.map((s, idx) =>
              idx === existingIdx
                ? {
                    ...s,
                    status: 'awaiting_approval' as const,
                    permission_id: event.permission_id,
                  }
                : s,
            )
          : [
              ...current.steps,
              {
                id: event.call_id,
                type: 'tool' as const,
                name: event.tool,
                arguments: event.arguments,
                status: 'awaiting_approval' as const,
                permission_id: event.permission_id,
                timestamp: Date.now(),
              },
            ];

      return {
        ...current,
        permissionRequest: event,
        reconnectedUnknown: false,
        steps: updatedSteps,
      };
    }

    case 'message': {
      const finalSteps = event.steps && event.steps.length > 0 ? event.steps : current.steps;
      return {
        ...current,
        finalMessage: event,
        reconnectedUnknown: false,
        // The stream can end without individual completion events for status steps.
        // A final message is authoritative: anything still marked running is done.
        steps: finalSteps.map((step) =>
          step.status === 'running' ? { ...step, status: 'completed' as const } : step,
        ),
      };
    }

    case 'error': {
      return {
        ...current,
        error: event.message,
        parentMessageId: event.parent_message_id ?? current.parentMessageId,
        reconnectedUnknown: false,
        steps: event.steps && event.steps.length > 0 ? event.steps : current.steps,
      };
    }

    case 'task_cancelled': {
      return {
        ...current,
        cancelled: true,
        parentMessageId: event.parent_message_id ?? current.parentMessageId,
        reconnectedUnknown: false,
        steps: event.steps && event.steps.length > 0 ? event.steps : current.steps,
      };
    }

    case 'chunk': {
      return {
        ...current,
        reconnectedUnknown: false,
        delta: (current.delta || '') + event.delta,
      };
    }

    default:
      return current;
  }
}

export interface RunsStore {
  runs: Record<string, RunState>;
  activeTaskId: string | null;
  setActiveTaskId: (id: string | null, sessionId?: string) => void;
  markRunUnknown: (taskId: string) => void;
  handleEvent: (event: ServerEvent) => void;
  clearRun: (taskId: string) => void;
  cancelActiveTask: () => void;
}

export const useRuns = create<RunsStore>((set, get) => ({
  runs: {},
  activeTaskId: null,

  setActiveTaskId: (id, sessionId) =>
    set((state) => ({
      activeTaskId: id,
      runs:
        id && sessionId
          ? {
              ...state.runs,
              [id]: { taskId: id, sessionId, parentMessageId: undefined, steps: [] },
            }
          : state.runs,
    })),

  markRunUnknown: (taskId) =>
    set((s) => {
      const existing = s.runs[taskId];
      if (!existing || existing.finalMessage || existing.error || existing.cancelled) {
        return s;
      }
      return {
        runs: {
          ...s.runs,
          [taskId]: { ...existing, reconnectedUnknown: true },
        },
      };
    }),

  cancelActiveTask: () => {
    const taskId = get().activeTaskId;
    if (!taskId) return;
    connection.sendFrame({ type: 'cancel_task', task_id: taskId });
  },

  handleEvent: (event) => {
    if (!('task_id' in event) || !event.task_id) return;
    const taskId = event.task_id;

    set((s) => {
      const current = s.runs[taskId];
      const next = runReducer(current, event);
      if (!next) return s;

      return {
        runs: { ...s.runs, [taskId]: next },
      };
    });
  },

  clearRun: (taskId) => {
    set((s) => {
      const copy = { ...s.runs };
      delete copy[taskId];
      return {
        runs: copy,
        activeTaskId: s.activeTaskId === taskId ? null : s.activeTaskId,
      };
    });
  },
}));

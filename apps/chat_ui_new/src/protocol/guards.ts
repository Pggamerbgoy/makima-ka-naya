/**
 * Narrow runtime type guards for WebSocket and REST payloads at the system boundary.
 * Spec: UI_SPEC.md section 8, AGENTS.md R1.
 */
import type { ServerEvent, VoiceServerEvent } from './events';
import type { Artifact, ArtifactKind, ExecutionStep } from './types';

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

const ARTIFACT_KINDS: ReadonlySet<string> = new Set<ArtifactKind>([
  'markdown', 'image', 'video', 'audio', 'chart', 'diagram', 'table',
  'code', 'html', 'document', 'diff', 'log', 'json', 'pdf',
]);

function isArtifact(v: unknown): v is Artifact {
  return (
    isRecord(v) &&
    typeof v.id === 'string' &&
    typeof v.kind === 'string' &&
    ARTIFACT_KINDS.has(v.kind)
  );
}

function asArtifacts(v: unknown): Artifact[] | undefined {
  if (!Array.isArray(v)) return undefined;
  return v.filter(isArtifact);
}

function asExecutionSteps(v: unknown): ExecutionStep[] | undefined {
  if (!Array.isArray(v)) return undefined;
  return v.filter((item): item is ExecutionStep => (
    isRecord(item) &&
    typeof item.id === 'string' &&
    (item.type === 'tool' || item.type === 'thought' || item.type === 'status') &&
    typeof item.status === 'string'
  ));
}

function asStringArray(v: unknown): string[] | undefined {
  if (!Array.isArray(v)) return undefined;
  return v.filter((x): x is string => typeof x === 'string');
}

function optStr(obj: Record<string, unknown>, key: string): string | undefined {
  const val = obj[key];
  return typeof val === 'string' ? val : undefined;
}

function optNum(obj: Record<string, unknown>, key: string): number | undefined {
  const val = obj[key];
  return typeof val === 'number' && Number.isFinite(val) ? val : undefined;
}

function optBool(obj: Record<string, unknown>, key: string): boolean | undefined {
  const val = obj[key];
  return typeof val === 'boolean' ? val : undefined;
}

/**
 * Validate and narrow an untrusted parsed JSON WebSocket payload into ServerEvent.
 * Returns null for malformed payloads or unrecognized event types.
 */
export function parseServerEvent(raw: unknown): ServerEvent | null {
  if (!isRecord(raw) || typeof raw.type !== 'string') {
    return null;
  }

  const base = {
    task_id: optStr(raw, 'task_id'),
    session_id: optStr(raw, 'session_id'),
  };

  switch (raw.type) {
    case 'pong':
      return { type: 'pong', timestamp: optNum(raw, 'timestamp') ?? Date.now() };

    case 'status':
      if (typeof raw.stage !== 'string') return null;
      return {
        ...base,
        type: 'status',
        stage: raw.stage,
        tool: optStr(raw, 'tool'),
        turn: optNum(raw, 'turn'),
        error: optStr(raw, 'error'),
        latency_ms: optNum(raw, 'latency_ms'),
        message_id: optStr(raw, 'message_id'),
      };

    case 'thought':
      if (typeof raw.content !== 'string') return null;
      return {
        ...base,
        type: 'thought',
        content: raw.content,
        turn: optNum(raw, 'turn') ?? 0,
      };

    case 'tool_call':
      if (typeof raw.id !== 'string' || typeof raw.name !== 'string') return null;
      return {
        ...base,
        type: 'tool_call',
        id: raw.id,
        name: raw.name,
        arguments: isRecord(raw.arguments) ? raw.arguments : {},
      };

    case 'tool_result':
      if (typeof raw.id !== 'string' || typeof raw.name !== 'string') return null;
      return {
        ...base,
        type: 'tool_result',
        id: raw.id,
        name: raw.name,
        result: raw.result,
        duration_ms: optNum(raw, 'duration_ms') ?? 0,
      };

    case 'permission_request':
      if (
        typeof raw.permission_id !== 'string' ||
        typeof raw.call_id !== 'string' ||
        typeof raw.tool !== 'string'
      ) {
        return null;
      }
      return {
        ...base,
        type: 'permission_request',
        permission_id: raw.permission_id,
        call_id: raw.call_id,
        tool: raw.tool,
        arguments: isRecord(raw.arguments) ? raw.arguments : {},
        risk_level: optStr(raw, 'risk_level'),
        reason: optStr(raw, 'reason'),
      };

    case 'message':
      if (typeof raw.content !== 'string') return null;
      return {
        ...base,
        type: 'message',
        content: raw.content,
        model: optStr(raw, 'model'),
        turn_count: optNum(raw, 'turn_count'),
        completed: optBool(raw, 'completed'),
        finish_reason: optStr(raw, 'finish_reason'),
        latency_ms: optNum(raw, 'latency_ms'),
        artifacts: asArtifacts(raw.artifacts),
        suggestions: asStringArray(raw.suggestions),
        steps: asExecutionSteps(raw.steps),
        message_id: optStr(raw, 'message_id'),
        parent_message_id: optStr(raw, 'parent_message_id'),
        variant_id: optStr(raw, 'variant_id'),
      };

    case 'error':
      if (typeof raw.message !== 'string') return null;
      return {
        ...base,
        type: 'error',
        message: raw.message,
        steps: asExecutionSteps(raw.steps),
        message_id: optStr(raw, 'message_id'),
        parent_message_id: optStr(raw, 'parent_message_id'),
      };

    case 'task_cancelled':
      return {
        ...base,
        type: 'task_cancelled',
        reason: optStr(raw, 'reason'),
        steps: asExecutionSteps(raw.steps),
        parent_message_id: optStr(raw, 'parent_message_id'),
      };

    case 'chunk':
      if (typeof raw.delta !== 'string') return null;
      return {
        ...base,
        type: 'chunk',
        delta: raw.delta,
      };

    case 'artifact_ready':
      if (!isArtifact(raw.artifact)) return null;
      return {
        ...base,
        type: 'artifact_ready',
        artifact: raw.artifact,
      };

    case 'artifact_error':
      if (typeof raw.message !== 'string') return null;
      return {
        ...base,
        type: 'artifact_error',
        message: raw.message,
      };

    default:
      return null;
  }
}

/**
 * Validate and narrow an untrusted parsed JSON WebSocket payload from /ws/voice.
 * Returns null for malformed payloads or unrecognized event types.
 */
export function parseVoiceServerEvent(raw: unknown): VoiceServerEvent | null {
  if (!isRecord(raw) || typeof raw.type !== 'string') {
    return null;
  }

  const base = {
    session_id: optStr(raw, 'session_id'),
  };

  switch (raw.type) {
    case 'voice_ready':
      if (typeof raw.model !== 'string') return null;
      return {
        ...base,
        type: 'voice_ready',
        model: raw.model,
        voice_name: optStr(raw, 'voice_name'),
        already_active: optBool(raw, 'already_active'),
        resumed: optBool(raw, 'resumed'),
      };

    case 'voice_stopped':
      return { ...base, type: 'voice_stopped' };

    case 'voice_pong':
      return { ...base, type: 'voice_pong' };

    case 'voice_reconnecting':
      return {
        ...base,
        type: 'voice_reconnecting',
        attempt: optNum(raw, 'attempt') ?? 1,
      };

    case 'voice_error':
      if (typeof raw.message !== 'string') return null;
      return {
        ...base,
        type: 'voice_error',
        message: raw.message,
      };

    case 'text':
      return {
        ...base,
        type: 'text',
        text: optStr(raw, 'text'),
      };

    case 'transcription':
      if (typeof raw.role !== 'string' || typeof raw.text !== 'string') return null;
      return {
        ...base,
        type: 'transcription',
        role: raw.role,
        text: raw.text,
        finished: optBool(raw, 'finished'),
      };

    case 'turn_complete':
      return { ...base, type: 'turn_complete' };

    case 'interrupted':
      return { ...base, type: 'interrupted' };

    case 'session_resumption_update':
      return {
        ...base,
        type: 'session_resumption_update',
        resumable: optBool(raw, 'resumable') ?? false,
      };

    case 'tool_call':
      if (typeof raw.name !== 'string') return null;
      return {
        ...base,
        type: 'tool_call',
        name: raw.name,
        args: isRecord(raw.args) ? raw.args : {},
        call_id: optStr(raw, 'call_id'),
      };

    case 'tool_result':
      if (typeof raw.name !== 'string' || typeof raw.call_id !== 'string') return null;
      return {
        ...base,
        type: 'tool_result',
        name: raw.name,
        call_id: raw.call_id,
        result: raw.result,
      };

    case 'tool_call_cancellation':
      return {
        ...base,
        type: 'tool_call_cancellation',
        call_ids: asStringArray(raw.call_ids) ?? [],
      };

    case 'background_task_result':
      if (typeof raw.task_id !== 'string' || typeof raw.status !== 'string') return null;
      return {
        ...base,
        type: 'background_task_result',
        task_id: raw.task_id,
        status: raw.status,
        result: raw.result,
        message: optStr(raw, 'message'),
      };

    default:
      return null;
  }
}

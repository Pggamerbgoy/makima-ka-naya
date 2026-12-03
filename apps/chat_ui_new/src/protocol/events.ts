/**
 * WebSocket protocol for /ws (chat) - makima/api/ws.py.
 * Every server event carries `task_id` (the client-chosen id of the user_message it belongs to).
 * Spec: UI_SPEC.md sections 6 and 7.
 */
import type { Artifact, ExecutionStep, ThinkingMode } from './types';

// ---------- Client -> server ----------
export interface AttachmentPayload {
  id: string;
  name: string;
  mime_type: string;
  size: number;
  text_preview?: string; // only text is sent; max 120_000 chars; max 5 attachments
}

export interface UserMessageFrame {
  type: 'user_message';
  task_id: string; // unique per send; reuse while running is rejected by the server
  message_id: string;
  session_id: string; // ALWAYS send. Server otherwise reuses the connection's previous session.
  content: string;
  attachments?: AttachmentPayload[];
  task: 'fast_chat' | 'deep_reasoning';
  thinking_mode: ThinkingMode;
  max_turns?: number;
  temperature?: number;
  system_prompt?: string;
  backend?: string;
  operation?: string; // stored in message metadata; e.g. 'send' | 'canvas_edit'
}

export type ClientFrame =
  | UserMessageFrame
  | { type: 'ping' }
  | { type: 'cancel_task'; task_id: string }
  | { type: 'permission_response'; permission_id: string; allowed: boolean };

// ---------- Server -> client ----------
interface Base {
  task_id?: string;
  session_id?: string;
}

export type ServerEvent =
  | (Base & {
      type: 'status';
      stage: string; // free-form: planning | dispatching_tools | generating_response | completed | cancelled | error | "Executing x..."
      tool?: string;
      turn?: number;
      error?: string;
      latency_ms?: number;
      message_id?: string;
    })
  | (Base & { type: 'thought'; content: string; turn: number })
  | (Base & { type: 'tool_call'; id: string; name: string; arguments: Record<string, unknown> })
  | (Base & { type: 'tool_result'; id: string; name: string; result: unknown; duration_ms: number })
  | (Base & {
      type: 'permission_request';
      permission_id: string;
      call_id: string;
      tool: string;
      arguments: Record<string, unknown>;
      risk_level?: string;
      reason?: string;
    }) // auto-denied by the server after 120 s or when the socket closes
  | (Base & {
      type: 'message';
      content: string;
      model?: string;
      turn_count?: number;
      completed?: boolean;
      finish_reason?: string;
      latency_ms?: number;
      artifacts?: Artifact[];
      suggestions?: string[];
      steps?: ExecutionStep[];
      message_id?: string;
      parent_message_id?: string;
      variant_id?: string;
    })
  | (Base & { type: 'error'; message: string; steps?: ExecutionStep[]; message_id?: string })
  | (Base & { type: 'task_cancelled'; reason?: string; steps?: ExecutionStep[] })
  | { type: 'pong'; timestamp: number }
  // Not emitted by the current server - handle defensively so streaming can be added later.
  | (Base & { type: 'chunk'; delta: string })
  | (Base & { type: 'artifact_ready'; artifact: Artifact })
  | (Base & { type: 'artifact_error'; message: string });

export type ConnectionState = 'connecting' | 'connected' | 'reconnecting' | 'offline';

// ---------- Voice: /ws/voice - makima/api/voice_ws.py ----------
export type VoiceClientFrame =
  | { type: 'start'; model?: string; voice_name?: string }
  | { type: 'stop' }
  | { type: 'ping' };
// Binary frames client -> server: PCM16 mono 16 kHz. Binary frames server -> client: PCM16 mono 24 kHz.

export type VoiceServerEvent =
  | { type: 'voice_ready'; model: string; voice_name?: string; already_active?: boolean }
  | { type: 'voice_stopped' }
  | { type: 'voice_pong' }
  | { type: 'voice_error'; message: string }
  | { type: 'text'; text?: string }
  | { type: 'turn_complete' }
  | { type: 'interrupted' };

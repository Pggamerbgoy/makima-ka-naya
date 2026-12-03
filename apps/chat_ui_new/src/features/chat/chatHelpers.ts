import type { ServerEvent, UserMessageFrame } from '../../protocol/events';
import type { SessionMessage, SessionSummary, UiSettings } from '../../protocol/types';
import type { RunState } from '../../state/runs';
import type { ComposerSendRequest } from './Composer';

const DEFAULT_SESSION_TITLES = new Set(['new session', 'new chat', 'untitled']);

export function shouldAutoTitleSession(
  session: Pick<SessionSummary, 'title' | 'message_count'>,
): boolean {
  return (
    session.message_count === 0 &&
    DEFAULT_SESSION_TITLES.has(session.title.trim().toLowerCase())
  );
}

export function titleFromFirstMessage(content: string, maxLength = 60): string {
  const normalized = content.trim().replace(/\s+/g, ' ');
  const characters = Array.from(normalized);
  if (characters.length <= maxLength) return normalized || 'New chat';
  return `${characters.slice(0, Math.max(1, maxLength - 1)).join('').trimEnd()}…`;
}

export function toAssistantSessionMessage(
  finalMsg: Extract<ServerEvent, { type: 'message' }>,
): SessionMessage {
  return {
    id: finalMsg.message_id || `msg-${Date.now()}`,
    role: 'assistant',
    content: finalMsg.content,
    metadata: {
      model: finalMsg.model,
      finish_reason: finalMsg.finish_reason,
      latency_ms: finalMsg.latency_ms,
      suggestions: finalMsg.suggestions,
      steps: finalMsg.steps,
      artifacts: finalMsg.artifacts,
    },
    created_at: Math.floor(Date.now() / 1000),
  };
}

export function toTerminalNoticeMessage(run: RunState): SessionMessage {
  return {
    id: `run-${run.taskId}-terminal`,
    role: 'system',
    content: run.error ? `The run failed: ${run.error}` : 'The run was cancelled.',
    metadata: {
      error: run.error,
      cancelled: run.cancelled,
    },
    created_at: Math.floor(Date.now() / 1000),
  };
}

export function buildUserMessageFrame(params: {
  taskId: string;
  messageId: string;
  sessionId: string;
  req: ComposerSendRequest;
  settings: UiSettings;
  operation: 'send' | 'regenerate';
}): UserMessageFrame {
  const { taskId, messageId, sessionId, req, settings, operation } = params;
  return {
    type: 'user_message',
    task_id: taskId,
    message_id: messageId,
    session_id: sessionId,
    content: req.content,
    attachments: req.attachments,
    task: req.taskMode,
    thinking_mode: req.thinkingMode,
    temperature: settings.temperature,
    max_turns: settings.max_turns,
    system_prompt: settings.system_prompt || undefined,
    backend: req.backend || settings.active_backend || undefined,
    operation,
  };
}

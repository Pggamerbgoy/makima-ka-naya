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
    parent_message_id: finalMsg.parent_message_id ?? null,
    variant_id: finalMsg.variant_id ?? null,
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

export function toTerminalNoticeMessage(
  run: RunState,
  opts?: { parentMessageId?: string; replaceMessageId?: string },
): SessionMessage {
  return {
    id: `run-${run.taskId}-terminal`,
    role: 'system',
    content: run.error ? `The run failed: ${run.error}` : 'The run was cancelled.',
    parent_message_id: opts?.parentMessageId ?? run.parentMessageId ?? null,
    metadata: {
      error: run.error,
      cancelled: run.cancelled,
      ...(opts?.replaceMessageId ? { replace_message_id: opts.replaceMessageId } : {}),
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
  parentMessageId?: string;
  replaceMessageId?: string;
  variantId?: string;
}): UserMessageFrame {
  const {
    taskId,
    messageId,
    sessionId,
    req,
    settings,
    operation,
    parentMessageId,
    replaceMessageId,
    variantId,
  } = params;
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
    parent_message_id: parentMessageId,
    replace_message_id: replaceMessageId,
    variant_id: variantId,
  };
}

export function parseVariantOrder(msg: SessionMessage): number {
  const raw = (msg.variant_id || '').trim();
  if (!raw || raw === 'default') return 1;
  const match = /^v(\d+)$/i.exec(raw);
  if (match && match[1]) {
    const parsed = Number.parseInt(match[1], 10);
    if (Number.isFinite(parsed) && parsed >= 1) return parsed;
  }
  return 1;
}

export function nextVariantIdForSiblings(siblings: SessionMessage[]): string {
  if (siblings.length === 0) return 'v1';
  let maxOrder = Math.max(1, siblings.length);
  for (const s of siblings) {
    const ord = parseVariantOrder(s);
    if (ord > maxOrder) maxOrder = ord;
  }
  return `v${maxOrder + 1}`;
}

export function getDefaultVariantIndex(variants: SessionMessage[]): number {
  for (let i = variants.length - 1; i >= 0; i--) {
    if (variants[i]?.metadata?.superseded !== true) {
      return i;
    }
  }
  return Math.max(0, variants.length - 1);
}

export interface MessageGroup {
  key: string;
  message: SessionMessage;
  variants: SessionMessage[];
}

export function groupMessageVariants(messages: SessionMessage[]): MessageGroup[] {
  const byParent = new Map<string, SessionMessage[]>();
  for (const m of messages) {
    if (m.role === 'assistant' && m.parent_message_id) {
      const list = byParent.get(m.parent_message_id);
      if (list) {
        list.push(m);
      } else {
        byParent.set(m.parent_message_id, [m]);
      }
    }
  }

  for (const list of byParent.values()) {
    if (list.length > 1) {
      list.sort((a, b) => {
        const orderDiff = parseVariantOrder(a) - parseVariantOrder(b);
        return orderDiff !== 0 ? orderDiff : a.created_at - b.created_at;
      });
    }
  }

  const seenParents = new Set<string>();
  const groups: MessageGroup[] = [];

  for (const m of messages) {
    if (m.role === 'assistant' && m.parent_message_id) {
      if (seenParents.has(m.parent_message_id)) {
        continue;
      }
      seenParents.add(m.parent_message_id);
      const variants = byParent.get(m.parent_message_id) ?? [m];
      const defaultIdx = getDefaultVariantIndex(variants);
      const representative = variants[defaultIdx] ?? m;
      groups.push({
        key: `parent:${m.parent_message_id}`,
        message: representative,
        variants,
      });
    } else {
      groups.push({
        key: m.id,
        message: m,
        variants: [m],
      });
    }
  }

  return groups;
}

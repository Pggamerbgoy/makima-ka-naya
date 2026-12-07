/**
 * ChatView — primary workbench conversation interface.
 * Spec: UI_SPEC.md 5.2, 6.1 to 6.5.
 */
import { useEffect, useRef, useState } from 'react';
import type { SessionMessage } from '../../protocol/types';
import { api } from '../../protocol/api';
import { newId } from '../../lib/id';
import { detectArtifacts } from '../../lib/detectArtifacts';
import { connection } from '../../state/connection';
import { useArtifacts } from '../../state/artifacts';
import { useRuns } from '../../state/runs';
import { useSessions } from '../../state/sessions';
import { useSettings } from '../../state/settings';
import { useUi } from '../../state/ui';
import { useVoice } from '../../state/voice';
import { ErrorState } from '../../components/ErrorState';
import { toast } from '../../components/toast';
import { Skeleton } from '../../components/Skeleton';
import { ChatStatusBanners } from './ChatStatusBanners';
import {
  buildUserMessageFrame,
  getDefaultVariantIndex,
  nextVariantIdForSiblings,
  shouldAutoTitleSession,
  titleFromFirstMessage,
  toAssistantSessionMessage,
  toTerminalNoticeMessage,
} from './chatHelpers';
import { Composer, type ComposerOptionsSnapshot, type ComposerSendRequest } from './Composer';
import { EmptyChat } from './EmptyChat';
import { MessageList } from './MessageList';

interface PendingRegenMeta {
  parentMessageId: string;
  replaceMessageId?: string;
  variantId: string;
}

export function ChatView() {
  const activeSessionId = useUi((s) => s.activeSessionId);
  const connectionState = useUi((s) => s.connection);
  const { createSession, loadSessions } = useSessions();
  const activeTaskId = useRuns((s) => s.activeTaskId);
  const activeRun = useRuns((s) => (s.activeTaskId ? s.runs[s.activeTaskId] : null));
  const voiceTurnSeq = useVoice((s) => s.lastTurnCompletedSeq);
  const voiceSessionId = useVoice((s) => s.sessionId);

  const [messages, setMessages] = useState<SessionMessage[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const historyRequestId = useRef(0);
  const skipNextFetchForSessionRef = useRef<string | null>(null);
  const activeTaskIdRef = useRef<string | null>(activeTaskId);
  activeTaskIdRef.current = activeTaskId;
  const pendingRegenByTaskRef = useRef<Map<string, PendingRegenMeta>>(new Map());
  const composerOptionsRef = useRef<ComposerOptionsSnapshot>({
    taskMode: 'fast_chat',
    thinkingMode: useSettings.getState().settings.thinking_mode,
    backend: useSettings.getState().settings.active_backend || undefined,
  });

  useEffect(() => {
    connection.connect(useSettings.getState().settings.ws_url || undefined);
  }, []);

  useEffect(() => {
    const unsubscribe = connection.onReconnect(async () => {
      if (!activeSessionId) return;
      const pendingTaskId = activeTaskIdRef.current;
      const fetched = await fetchSessionMessages(activeSessionId);
      if (pendingTaskId && fetched) {
        if (fetched.some((m) => m.id === `assistant_${pendingTaskId}`)) {
          useRuns.getState().setActiveTaskId(null);
        } else {
          useRuns.getState().markRunUnknown(pendingTaskId);
        }
      }
    });
    return () => unsubscribe();
  }, [activeSessionId]);

  useEffect(() => {
    if (!activeSessionId) {
      historyRequestId.current += 1;
      setMessages([]);
      setError(null);
      setLoading(false);
      return;
    }
    setMessages([]);
    setError(null);
    if (skipNextFetchForSessionRef.current === activeSessionId) {
      skipNextFetchForSessionRef.current = null;
      return;
    }
    void fetchSessionMessages(activeSessionId);
    return () => {
      historyRequestId.current += 1;
    };
  }, [activeSessionId]);

  useEffect(() => {
    if (
      voiceTurnSeq > 0 &&
      activeSessionId &&
      voiceSessionId === activeSessionId &&
      !activeTaskIdRef.current
    ) {
      void fetchSessionMessages(activeSessionId);
    }
  }, [voiceTurnSeq, voiceSessionId, activeSessionId]);

  async function fetchSessionMessages(sessionId: string): Promise<SessionMessage[] | null> {
    const requestId = ++historyRequestId.current;
    setLoading(true);
    setError(null);
    try {
      const session = await api.getSession(sessionId);
      if (requestId !== historyRequestId.current) return null;
      const msgs = session.messages || [];
      setMessages(msgs);
      const detected = msgs
        .filter((m) => m.metadata?.superseded !== true)
        .flatMap((m) => detectArtifacts(m.content, { messageId: m.id, sessionId }));
      if (detected.length > 0) useArtifacts.getState().addArtifacts(detected);
      setLoading(false);
      return msgs;
    } catch (err: unknown) {
      if (requestId !== historyRequestId.current) return null;
      setError(err instanceof Error ? err.message : 'Failed to load conversation history');
      setLoading(false);
      return null;
    }
  }

  useEffect(() => {
    if (!activeRun || (!activeRun.finalMessage && !activeRun.error && !activeRun.cancelled)) return;
    const runSessionId = activeRun.sessionId;
    const finalMsg = activeRun.finalMessage;
    const regenMeta = pendingRegenByTaskRef.current.get(activeRun.taskId);
    pendingRegenByTaskRef.current.delete(activeRun.taskId);
    useRuns.getState().setActiveTaskId(null);
    if (!activeSessionId || runSessionId !== activeSessionId) return;

    if (finalMsg) {
      const baseAssistant = toAssistantSessionMessage(finalMsg);
      const resolvedParentId = baseAssistant.parent_message_id ?? regenMeta?.parentMessageId ?? null;
      const resolvedVariantId = baseAssistant.variant_id ?? regenMeta?.variantId ?? null;
      const assistantMessage: SessionMessage = {
        ...baseAssistant,
        parent_message_id: resolvedParentId,
        variant_id: resolvedVariantId,
      };
      const explicitArtifacts = finalMsg.artifacts || [];
      const detected = detectArtifacts(finalMsg.content, {
        messageId: assistantMessage.id,
        sessionId: activeSessionId,
      });
      useArtifacts.getState().addArtifacts([...explicitArtifacts, ...detected]);

      setMessages((prev) => {
        if (!regenMeta && !resolvedParentId) {
          return [...prev, assistantMessage];
        }
        const isSibling = (m: SessionMessage): boolean =>
          m.role === 'assistant' &&
          ((resolvedParentId !== null && m.parent_message_id === resolvedParentId) ||
            (regenMeta?.replaceMessageId !== undefined && m.id === regenMeta.replaceMessageId));

        const hasExistingSibling = prev.some(isSibling);
        if (!regenMeta && !hasExistingSibling) {
          return [...prev, assistantMessage];
        }

        const updated = prev.map((m) =>
          isSibling(m)
            ? {
                ...m,
                parent_message_id: resolvedParentId ?? m.parent_message_id ?? null,
                metadata: { ...m.metadata, superseded: true },
              }
            : m,
        );

        let insertAt = -1;
        for (let i = updated.length - 1; i >= 0; i--) {
          const item = updated[i];
          if (item && isSibling(item)) {
            insertAt = i + 1;
            break;
          }
        }
        if (insertAt < 0 && resolvedParentId) {
          const parentIdx = updated.findIndex((m) => m.id === resolvedParentId);
          if (parentIdx >= 0) {
            insertAt = parentIdx + 1;
          }
        }
        if (insertAt >= 0 && insertAt < updated.length) {
          return [...updated.slice(0, insertAt), assistantMessage, ...updated.slice(insertAt)];
        }
        return [...updated, assistantMessage];
      });

      useVoice.getState().speakIfReadAloud(finalMsg.content);
      void loadSessions();
      return;
    }
    setMessages((prev) => [
      ...prev,
      toTerminalNoticeMessage(activeRun, {
        parentMessageId: regenMeta?.parentMessageId ?? activeRun.parentMessageId,
        replaceMessageId: regenMeta?.replaceMessageId,
      }),
    ]);
  }, [
    activeRun?.cancelled,
    activeRun?.error,
    activeRun?.finalMessage,
    activeRun?.parentMessageId,
    activeRun?.sessionId,
    activeRun?.taskId,
    activeSessionId,
    loadSessions,
  ]);

  function handleOptimisticSend(
    content: string,
    _taskId: string,
    messageId: string,
    attachments?: ComposerSendRequest['attachments'],
  ) {
    setMessages((prev) => [
      ...prev,
      {
        id: messageId,
        role: 'user',
        content,
        metadata: attachments?.length ? { attachments } : {},
        created_at: Math.floor(Date.now() / 1000),
      },
    ]);
  }

  async function handleComposerSend(req: ComposerSendRequest): Promise<boolean> {
    let sessionId = activeSessionId;
    if (!sessionId) {
      const created = await createSession();
      if (created) {
        skipNextFetchForSessionRef.current = created;
        sessionId = created;
      } else {
        return false;
      }
    }

    const taskId = newId();
    const messageId = newId();
    const settings = useSettings.getState().settings;
    const accepted = connection.sendFrame(
      buildUserMessageFrame({ taskId, messageId, sessionId, req, settings, operation: 'send' }),
    );
    if (!accepted) {
      toast.error('Message queue is full. Your draft is still here; reconnect, then send again.');
      return false;
    }
    const existingSession = useSessions.getState().byId[sessionId];
    if (existingSession && shouldAutoTitleSession(existingSession)) {
      void useSessions.getState().patchSession(sessionId, {
        title: titleFromFirstMessage(req.content),
      });
    }
    handleOptimisticSend(req.content, taskId, messageId, req.attachments);
    useRuns.getState().setActiveTaskId(taskId, sessionId);
    return true;
  }

  function handleRegenerate(target: SessionMessage) {
    if (!activeSessionId || activeTaskId) return;
    const msgIndex = messages.findIndex((m) => m.id === target.id);
    if (msgIndex < 0 && !target.parent_message_id) return;

    let prevUser: SessionMessage | undefined;
    if (target.parent_message_id) {
      prevUser = messages.find((m) => m.role === 'user' && m.id === target.parent_message_id);
    }
    if (!prevUser) {
      const searchEnd = msgIndex >= 0 ? msgIndex : messages.length;
      for (let i = searchEnd - 1; i >= 0; i--) {
        const candidate = messages[i];
        if (candidate?.role === 'user') {
          prevUser = candidate;
          break;
        }
      }
    }
    if (!prevUser) return;

    const parentMessageId = prevUser.id;
    let replaceMessageId: string | undefined;
    if (target.role === 'assistant') {
      replaceMessageId = target.id;
    } else if (target.role === 'system') {
      const explicitReplaceId =
        typeof target.metadata?.replace_message_id === 'string' &&
        target.metadata.replace_message_id
          ? target.metadata.replace_message_id
          : undefined;
      if (explicitReplaceId) {
        replaceMessageId = explicitReplaceId;
      } else {
        const matchingSiblings = messages.filter(
          (m) => m.role === 'assistant' && m.parent_message_id === parentMessageId,
        );
        if (matchingSiblings.length > 0) {
          replaceMessageId = matchingSiblings[getDefaultVariantIndex(matchingSiblings)]?.id;
        } else {
          const prevUserIdx = messages.findIndex((m) => m.id === parentMessageId);
          const nextUserIdx =
            prevUserIdx >= 0
              ? messages.findIndex((m, idx) => idx > prevUserIdx && m.role === 'user')
              : -1;
          const endIdx =
            nextUserIdx >= 0
              ? Math.min(nextUserIdx, msgIndex >= 0 ? msgIndex : messages.length)
              : msgIndex >= 0
                ? msgIndex
                : messages.length;
          for (let i = endIdx - 1; i > prevUserIdx; i--) {
            const candidate = messages[i];
            if (candidate?.role === 'assistant') {
              replaceMessageId = candidate.id;
              break;
            }
          }
        }
      }
      if (!replaceMessageId) {
        const terminalMatch = /^run-(.+)-terminal$/.exec(target.id);
        if (terminalMatch?.[1]) {
          replaceMessageId = `assistant_${terminalMatch[1]}`;
        }
      }
    }

    const siblings = messages.filter(
      (m) =>
        m.role === 'assistant' &&
        (m.parent_message_id === parentMessageId ||
          (replaceMessageId !== undefined && m.id === replaceMessageId)),
    );
    const variantId = nextVariantIdForSiblings(siblings);

    const taskId = newId();
    const settings = useSettings.getState().settings;
    const activeOpts = composerOptionsRef.current;
    const accepted = connection.sendFrame(
      buildUserMessageFrame({
        taskId,
        messageId: newId(),
        sessionId: activeSessionId,
        req: {
          content: prevUser.content,
          taskMode: activeOpts.taskMode,
          thinkingMode: activeOpts.thinkingMode,
          backend: activeOpts.backend,
        },
        settings,
        operation: 'regenerate',
        parentMessageId,
        replaceMessageId,
        variantId,
      }),
    );
    if (!accepted) {
      toast.error('Message queue is full. Reconnect before regenerating this response.');
      return;
    }

    pendingRegenByTaskRef.current.set(taskId, {
      parentMessageId,
      replaceMessageId,
      variantId,
    });
    if (target.role === 'system') {
      setMessages((prev) => prev.filter((m) => m.id !== target.id));
    }
    useRuns.getState().setActiveTaskId(taskId, activeSessionId);
  }

  return (
    <div className="flex flex-col h-full min-h-0 overflow-hidden bg-canvas text-ink min-w-0">
      <h1 className="sr-only">Conversation</h1>
      <ChatStatusBanners
        connectionState={connectionState}
        hasActiveUnfinishedRun={Boolean(activeRun && !activeRun.finalMessage)}
        canRefresh={Boolean(activeSessionId)}
        onRefresh={() => activeSessionId && void fetchSessionMessages(activeSessionId)}
      />

      {loading && messages.length === 0 && (
        <div className="flex-1 p-6 space-y-4 max-w-[var(--measure)] mx-auto w-full">
          <Skeleton height="50px" width="70%" className="ml-auto" />
          <Skeleton height="120px" width="95%" />
          <Skeleton height="40px" width="60%" className="ml-auto" />
        </div>
      )}

      {!loading && error && (
        <div className="flex-1 flex items-center justify-center p-4">
          <ErrorState
            title="Failed to load chat history"
            message={error}
            onRetry={() => activeSessionId && void fetchSessionMessages(activeSessionId)}
          />
        </div>
      )}

      {!loading && !error && (!activeSessionId || messages.length === 0) && (
        <div className="flex-1 min-h-0 overflow-y-auto">
          <EmptyChat
            onSelectPrompt={(p) =>
              void handleComposerSend({
                content: p,
                taskMode: composerOptionsRef.current.taskMode,
                thinkingMode: composerOptionsRef.current.thinkingMode,
                backend: composerOptionsRef.current.backend,
              })
            }
          />
        </div>
      )}

      {(!loading || messages.length > 0) && messages.length > 0 && (
        <MessageList
          messages={messages}
          activeRun={activeRun}
          onRefreshRun={() => activeSessionId && void fetchSessionMessages(activeSessionId)}
          onSelectSuggestion={(sug) =>
            void handleComposerSend({
              content: sug,
              taskMode: composerOptionsRef.current.taskMode,
              thinkingMode: composerOptionsRef.current.thinkingMode,
              backend: composerOptionsRef.current.backend,
            })
          }
          onRegenerate={handleRegenerate}
        />
      )}

      <Composer
        sessionId={activeSessionId}
        onOptimisticSend={handleOptimisticSend}
        onSend={handleComposerSend}
        onOptionsChange={(opts) => {
          composerOptionsRef.current = opts;
        }}
      />
    </div>
  );
}

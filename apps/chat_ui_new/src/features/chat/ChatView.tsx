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
import { ErrorState } from '../../components/ErrorState';
import { toast } from '../../components/toast';
import { Skeleton } from '../../components/Skeleton';
import { ChatStatusBanners } from './ChatStatusBanners';
import {
  buildUserMessageFrame,
  shouldAutoTitleSession,
  titleFromFirstMessage,
  toAssistantSessionMessage,
  toTerminalNoticeMessage,
} from './chatHelpers';
import { Composer, type ComposerSendRequest } from './Composer';
import { EmptyChat } from './EmptyChat';
import { MessageList } from './MessageList';

export function ChatView() {
  const activeSessionId = useUi((s) => s.activeSessionId);
  const connectionState = useUi((s) => s.connection);
  const { createSession, loadSessions } = useSessions();
  const activeTaskId = useRuns((s) => s.activeTaskId);
  const activeRun = useRuns((s) => (s.activeTaskId ? s.runs[s.activeTaskId] : null));

  const [messages, setMessages] = useState<SessionMessage[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const historyRequestId = useRef(0);
  const skipNextFetchForSessionRef = useRef<string | null>(null);
  const activeTaskIdRef = useRef<string | null>(activeTaskId);
  activeTaskIdRef.current = activeTaskId;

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

  async function fetchSessionMessages(sessionId: string): Promise<SessionMessage[] | null> {
    const requestId = ++historyRequestId.current;
    setLoading(true);
    setError(null);
    try {
      const session = await api.getSession(sessionId);
      if (requestId !== historyRequestId.current) return null;
      const msgs = session.messages || [];
      setMessages(msgs);
      const detected = msgs.flatMap((m) => detectArtifacts(m.content, { messageId: m.id, sessionId }));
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
    useRuns.getState().setActiveTaskId(null);
    if (!activeSessionId || runSessionId !== activeSessionId) return;

    if (finalMsg) {
      const assistantMessage = toAssistantSessionMessage(finalMsg);
      const explicitArtifacts = finalMsg.artifacts || [];
      const detected = detectArtifacts(finalMsg.content, {
        messageId: assistantMessage.id,
        sessionId: activeSessionId,
      });
      useArtifacts.getState().addArtifacts([...explicitArtifacts, ...detected]);
      setMessages((prev) => [...prev, assistantMessage]);
      void loadSessions();
      return;
    }
    setMessages((prev) => [...prev, toTerminalNoticeMessage(activeRun)]);
  }, [
    activeRun?.cancelled,
    activeRun?.error,
    activeRun?.finalMessage,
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

  function handleRegenerate(lastAssistant: SessionMessage) {
    if (!activeSessionId) return;
    const msgIndex = messages.findIndex((m) => m.id === lastAssistant.id);
    const prevUser = messages.slice(0, msgIndex).reverse().find((m) => m.role === 'user');
    if (!prevUser) return;

    const taskId = newId();
    const settings = useSettings.getState().settings;
    const accepted = connection.sendFrame(
      buildUserMessageFrame({
        taskId,
        messageId: newId(),
        sessionId: activeSessionId,
        req: { content: prevUser.content, taskMode: 'fast_chat', thinkingMode: settings.thinking_mode },
        settings,
        operation: 'regenerate',
      }),
    );
    if (!accepted) {
      toast.error('Message queue is full. Reconnect before regenerating this response.');
      return;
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
              void handleComposerSend({ content: p, taskMode: 'fast_chat', thinkingMode: 'auto' })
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
            void handleComposerSend({ content: sug, taskMode: 'fast_chat', thinkingMode: 'auto' })
          }
          onRegenerate={handleRegenerate}
        />
      )}

      <Composer
        sessionId={activeSessionId}
        onOptimisticSend={handleOptimisticSend}
        onSend={handleComposerSend}
      />
    </div>
  );
}

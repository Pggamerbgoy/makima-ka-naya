/**
 * Composer — multi-line input with autosize, mode toggles, backend picker, text attachments, and queued sends.
 * Spec: UI_SPEC.md 5.2.
 */
import {
  type ChangeEvent,
  type ClipboardEvent,
  type DragEvent,
  type KeyboardEvent,
  useEffect,
  useRef,
  useState,
} from 'react';
import clsx from 'clsx';
import type { AttachmentPayload, UserMessageFrame } from '../../protocol/events';
import type { Backend, ThinkingMode } from '../../protocol/types';
import { api } from '../../protocol/api';
import { newId } from '../../lib/id';
import { connection } from '../../state/connection';
import { useRuns } from '../../state/runs';
import { useSettings } from '../../state/settings';
import { toast } from '../../components/toast';
import { readAttachmentFiles, type StagedAttachment } from './attachments';
import {
  clearDraftStorage,
  purgeAllDraftStorage,
  readDraftStorage,
  writeDraftStorage,
} from './composerDrafts';
import { ComposerAttachmentBar } from './ComposerAttachmentBar';
import { ComposerQueuedBanner } from './ComposerQueuedBanner';
import { ComposerToolbar } from './ComposerToolbar';

export interface ComposerSendRequest {
  content: string;
  taskMode: 'fast_chat' | 'deep_reasoning';
  thinkingMode: ThinkingMode;
  backend?: string;
  attachments?: AttachmentPayload[];
}

export interface ComposerOptionsSnapshot {
  taskMode: 'fast_chat' | 'deep_reasoning';
  thinkingMode: ThinkingMode;
  backend?: string;
}

export interface ComposerProps {
  sessionId: string | null;
  onOptimisticSend?: (content: string, taskId: string, messageId: string, attachments?: AttachmentPayload[]) => void;
  onSend?: (req: ComposerSendRequest) => Promise<boolean | void> | boolean | void;
  onOptionsChange?: (opts: ComposerOptionsSnapshot) => void;
}

interface QueuedMessage {
  req: ComposerSendRequest;
  sessionId: string | null;
}

export function Composer({ sessionId, onOptimisticSend, onSend, onOptionsChange }: ComposerProps) {
  const defaultBackend = useSettings((s) => s.settings.active_backend);
  const defaultThinkingMode = useSettings((s) => s.settings.thinking_mode);
  const localPersistence = useSettings((s) => s.settings.local_session_persistence);
  const [content, setContent] = useState('');
  const [taskMode, setTaskMode] = useState<'fast_chat' | 'deep_reasoning'>('fast_chat');
  const [thinkingMode, setThinkingMode] = useState<ThinkingMode>(defaultThinkingMode);
  const [selectedBackend, setSelectedBackend] = useState(defaultBackend);
  const [backends, setBackends] = useState<Backend[]>([]);
  const [attachments, setAttachments] = useState<StagedAttachment[]>([]);
  const [dragActive, setDragActive] = useState(false);
  const [queuedMessage, setQueuedMessage] = useState<QueuedMessage | null>(null);

  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const prevSessionRef = useRef<string | null>(sessionId);
  const onOptionsChangeRef = useRef(onOptionsChange);
  onOptionsChangeRef.current = onOptionsChange;

  const activeTaskId = useRuns((s) => s.activeTaskId);
  const activeRun = useRuns((s) => (s.activeTaskId ? s.runs[s.activeTaskId] : null));
  const isRunning = Boolean(activeTaskId);

  useEffect(() => {
    setSelectedBackend(defaultBackend);
  }, [defaultBackend]);

  useEffect(() => {
    setThinkingMode(defaultThinkingMode);
  }, [defaultThinkingMode]);

  useEffect(() => {
    onOptionsChangeRef.current?.({
      taskMode,
      thinkingMode,
      backend: selectedBackend || undefined,
    });
  }, [taskMode, thinkingMode, selectedBackend]);

  useEffect(() => {
    if (!localPersistence) {
      purgeAllDraftStorage();
    }
  }, [localPersistence]);

  useEffect(() => {
    let active = true;
    if (typeof api.status !== 'function') return;
    api
      .status()
      .then((res) => {
        if (active && res?.providers?.backends) setBackends(Object.values(res.providers.backends));
      })
      .catch(() => {
        /* Backend picker falls back to Automatic when offline */
      });
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    const prev = prevSessionRef.current;
    prevSessionRef.current = sessionId;

    if (!sessionId) {
      if (prev !== null) {
        setContent('');
        setAttachments([]);
        if (textareaRef.current) textareaRef.current.style.height = 'auto';
      }
      return;
    }

    setContent(
      readDraftStorage(
        sessionId,
        useSettings.getState().settings.local_session_persistence,
      ),
    );
    if (textareaRef.current) textareaRef.current.style.height = 'auto';
  }, [sessionId]);

  function resetComposerDraft() {
    setContent('');
    setAttachments([]);
    clearDraftStorage(sessionId);
    if (textareaRef.current) textareaRef.current.style.height = 'auto';
  }

  function handleContentChange(e: ChangeEvent<HTMLTextAreaElement>) {
    const val = e.target.value;
    setContent(val);
    const el = textareaRef.current;
    if (el) {
      el.style.height = 'auto';
      el.style.height = `${Math.min(el.scrollHeight, 240)}px`;
    }
    writeDraftStorage(sessionId, val, localPersistence);
  }

  async function ingestFiles(files: FileList | File[]) {
    const { accepted, rejected } = await readAttachmentFiles(files, attachments.length);
    if (accepted.length > 0) setAttachments((prev) => [...prev, ...accepted]);
    for (const errMsg of rejected) toast.warn(errMsg);
  }

  function handleDrop(e: DragEvent<HTMLDivElement>) {
    e.preventDefault();
    setDragActive(false);
    if (e.dataTransfer?.files?.length) void ingestFiles(e.dataTransfer.files);
  }

  function handlePaste(e: ClipboardEvent<HTMLTextAreaElement>) {
    if (e.clipboardData?.files?.length) {
      e.preventDefault();
      void ingestFiles(e.clipboardData.files);
    }
  }

  async function dispatchRequest(req: ComposerSendRequest): Promise<boolean> {
    const text = req.content.trim();
    if (!text) return false;

    if (onSend) {
      const accepted = await onSend(req);
      if (accepted === false) return false;
      resetComposerDraft();
      return true;
    }
    if (!sessionId) return false;

    const taskId = newId();
    const messageId = newId();
    const frame: UserMessageFrame = {
      type: 'user_message',
      task_id: taskId,
      message_id: messageId,
      session_id: sessionId,
      content: text,
      attachments: req.attachments,
      task: req.taskMode,
      thinking_mode: req.thinkingMode,
      backend: req.backend || undefined,
    };
    if (!connection.sendFrame(frame)) {
      toast.error('Message queue is full. Your draft is still here; reconnect, then send again.');
      return false;
    }
    useRuns.getState().setActiveTaskId(taskId, sessionId);
    onOptimisticSend?.(text, taskId, messageId, req.attachments);
    resetComposerDraft();
    return true;
  }

  function handleSubmit() {
    const text = content.trim();
    if (!text) return;

    const req: ComposerSendRequest = {
      content: text,
      taskMode,
      thinkingMode,
      backend: selectedBackend || undefined,
      attachments: attachments.length > 0 ? attachments.map((a) => a.payload) : undefined,
    };

    if (isRunning) {
      if (!queuedMessage) {
        setQueuedMessage({ req, sessionId });
        resetComposerDraft();
      }
      return;
    }
    void dispatchRequest(req);
  }

  function handleCancel() {
    if (activeTaskId) {
      setQueuedMessage(null);
      if (!connection.sendFrame({ type: 'cancel_task', task_id: activeTaskId })) {
        toast.warn('Reconnect before cancelling this task.');
      }
    }
  }

  function handleKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.nativeEvent.isComposing) return;
    if (e.key === 'Enter' && (!e.shiftKey || e.ctrlKey || e.metaKey)) {
      e.preventDefault();
      handleSubmit();
    }
  }

  useEffect(() => {
    if (!isRunning && queuedMessage && queuedMessage.sessionId === sessionId) {
      if (activeRun?.cancelled) {
        setQueuedMessage(null);
        return;
      }
      const next = queuedMessage;
      setQueuedMessage(null);
      void dispatchRequest(next.req).then((accepted) => {
        if (accepted) return;
        setContent(next.req.content);
        setAttachments((next.req.attachments || []).map((payload) => ({
          payload,
          truncated: (payload.text_preview?.length ?? 0) >= 120_000,
        })));
        setTaskMode(next.req.taskMode);
        setThinkingMode(next.req.thinkingMode);
        setSelectedBackend(next.req.backend || defaultBackend);
        writeDraftStorage(sessionId, next.req.content, localPersistence);
      });
    }
  }, [isRunning, queuedMessage, sessionId, activeRun?.cancelled, localPersistence]);

  return (
    <div
      className="composer-dock shrink-0 flex flex-col border-t border-line bg-panel p-3 gap-2"
      onDragOver={(e) => {
        e.preventDefault();
        setDragActive(true);
      }}
      onDragLeave={() => setDragActive(false)}
      onDrop={handleDrop}
    >
      {queuedMessage && (
        <ComposerQueuedBanner
          queuedContent={queuedMessage.req.content}
          isSameSession={queuedMessage.sessionId === sessionId}
          onClear={() => setQueuedMessage(null)}
        />
      )}

      <ComposerAttachmentBar
        attachments={attachments}
        onRemove={(id) => setAttachments((prev) => prev.filter((a) => a.payload.id !== id))}
      />

      <div
        className={clsx(
          'relative rounded-lg bg-raised border transition-all p-2 focus-within:border-accent focus-within:ring-1 focus-within:ring-accent',
          dragActive ? 'border-accent ring-1 ring-accent' : 'border-line',
        )}
      >
        <textarea
          id="chat-composer"
          aria-label="Message NEURIX AI"
          ref={textareaRef}
          rows={1}
          value={content}
          onChange={handleContentChange}
          onKeyDown={handleKeyDown}
          onPaste={handlePaste}
          placeholder={isRunning ? 'Run in progress... Type to queue next message' : 'Message NEURIX AI...'}
          className="w-full resize-none bg-transparent text-sm text-ink placeholder:text-ink-faint focus:outline-none min-h-[38px] max-h-[240px] overflow-y-auto leading-relaxed"
        />

        <ComposerToolbar
          fileInputRef={fileInputRef}
          attachmentCount={attachments.length}
          onFilesSelected={(files) => void ingestFiles(files)}
          taskMode={taskMode}
          onToggleTaskMode={() => setTaskMode((m) => (m === 'fast_chat' ? 'deep_reasoning' : 'fast_chat'))}
          thinkingMode={thinkingMode}
          onCycleThinkingMode={() => {
            const modes: ThinkingMode[] = ['off', 'auto', 'on'];
            setThinkingMode(modes[(modes.indexOf(thinkingMode) + 1) % modes.length] ?? 'auto');
          }}
          backends={backends}
          selectedBackend={selectedBackend}
          onSelectBackend={setSelectedBackend}
          charCount={content.length}
          isOverCharWarn={content.length > 100_000}
          isRunning={isRunning}
          canSend={Boolean(content.trim())}
          onSend={handleSubmit}
          onCancel={handleCancel}
        />
      </div>
    </div>
  );
}

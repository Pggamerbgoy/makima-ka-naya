/**
 * ArtifactView — tabbed inspector viewer for structured & detected artifacts.
 * Spec: UI_SPEC.md 5.4.
 */
import { lazy, Suspense, useEffect, useMemo, useState } from 'react';
import { Sparkles } from 'lucide-react';
import { toast } from '../../components/toast';
import { copyToClipboard } from '../../lib/clipboard';
import { detectArtifacts } from '../../lib/detectArtifacts';
import { newId } from '../../lib/id';
import type { Artifact } from '../../protocol/types';
import { useArtifacts } from '../../state/artifacts';
import { connection } from '../../state/connection';
import { useRuns } from '../../state/runs';
import { useSessions } from '../../state/sessions';
import { useSettings } from '../../state/settings';
import { useUi } from '../../state/ui';
import { getArtifactKindIcon } from './ArtifactKindIcon';
import {
  getArtifactTextPayload,
  triggerArtifactDownload,
} from './artifactHelpers';
import { ArtifactToolbar } from './ArtifactToolbar';
import { CodeViewer } from './viewers/CodeViewer';
import { DiffViewer } from './viewers/DiffViewer';
import { HtmlViewer } from './viewers/HtmlViewer';
import { JsonViewerWrapper } from './viewers/JsonViewerWrapper';
import { MarkdownViewer } from './viewers/MarkdownViewer';
import { MediaViewer } from './viewers/MediaViewer';
import { TableViewer } from './viewers/TableViewer';

const LazyChartViewer = lazy(() =>
  import('./viewers/ChartViewer').then((m) => ({ default: m.ChartViewer })),
);
const LazyDiagramViewer = lazy(() =>
  import('./viewers/DiagramViewer').then((m) => ({ default: m.DiagramViewer })),
);

const MAX_CONTENT_LENGTH = 200 * 1024;

export function ArtifactView() {
  const selectedMessage = useUi((s) => s.selectedMessage);
  const activeSessionId = useUi((s) => s.activeSessionId);
  const { setView, setActiveSession } = useUi();
  const { artifacts: storeArtifacts, selectedArtifactId, setSelectedArtifactId } = useArtifacts();

  const [activeTabIdx, setActiveTabIdx] = useState(0);
  const [fullscreen, setFullscreen] = useState(false);
  const [showAllContent, setShowAllContent] = useState(false);
  const [copied, setCopied] = useState(false);

  const currentArtifacts = useMemo<Artifact[]>(() => {
    if (selectedMessage) {
      const explicit = selectedMessage.metadata.artifacts || [];
      const detected = detectArtifacts(selectedMessage.content, {
        messageId: selectedMessage.id,
        sessionId: activeSessionId || undefined,
      });
      const map = new Map<string, Artifact>();
      explicit.forEach((a) => map.set(a.id, a));
      detected.forEach((a) => {
        if (!map.has(a.id)) map.set(a.id, a);
      });
      const msgArtifacts = Array.from(map.values());
      if (selectedArtifactId && !msgArtifacts.some((a) => a.id === selectedArtifactId)) {
        const external = storeArtifacts.find((a) => a.id === selectedArtifactId);
        if (external) return [external];
      }
      return msgArtifacts;
    }

    if (selectedArtifactId) {
      const found = storeArtifacts.find((a) => a.id === selectedArtifactId);
      if (found) return [found];
    }

    return storeArtifacts;
  }, [selectedMessage, selectedArtifactId, storeArtifacts, activeSessionId]);

  useEffect(() => {
    if (selectedArtifactId) {
      const idx = currentArtifacts.findIndex((a) => a.id === selectedArtifactId);
      setActiveTabIdx(idx >= 0 ? idx : 0);
    } else {
      setActiveTabIdx(0);
    }
    setShowAllContent(false);
  }, [selectedMessage?.id, selectedArtifactId, currentArtifacts.length]);

  useEffect(() => {
    if (!fullscreen) return;
    function onKeyDown(e: KeyboardEvent) {
      if (e.key === 'Escape') setFullscreen(false);
    }
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [fullscreen]);

  const activeArtifact = currentArtifacts[activeTabIdx] || currentArtifacts[0] || null;
  const rawContent = activeArtifact?.content || '';
  const isTooLarge = rawContent.length > MAX_CONTENT_LENGTH;

  const displayArtifact = useMemo(() => {
    if (!activeArtifact || !isTooLarge || showAllContent) return activeArtifact;
    return { ...activeArtifact, content: rawContent.slice(0, MAX_CONTENT_LENGTH) };
  }, [activeArtifact, isTooLarge, showAllContent, rawContent]);

  if (!activeArtifact || !displayArtifact) {
    return (
      <div className="flex h-full flex-col items-center justify-center p-6 text-center text-ink-dim">
        <Sparkles className="h-8 w-8 text-ink-dim/40 mb-2" />
        <p className="text-sm font-medium text-ink">No artifacts selected</p>
        <p className="mt-1 text-xs text-ink-dim max-w-xs">
          Select a message with code, tables, HTML, or media to view artifacts in this inspector.
        </p>
      </div>
    );
  }

  const isDownloadable =
    displayArtifact.downloadable === true ||
    Boolean(displayArtifact.content) ||
    displayArtifact.data !== undefined;

  const handleCopy = async () => {
    if (await copyToClipboard(getArtifactTextPayload(displayArtifact))) {
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } else {
      toast.error('Clipboard copy unavailable');
    }
  };

  const handleCanvasEdit = async () => {
    let targetSessionId = activeSessionId;
    if (!targetSessionId) {
      targetSessionId = await useSessions.getState().createSession(
        `Edit ${displayArtifact.title || displayArtifact.kind}`,
      );
      if (targetSessionId) setActiveSession(targetSessionId);
    }
    if (!targetSessionId) {
      toast.error('Start a chat session before editing an artifact in canvas');
      return;
    }

    const taskId = newId();
    const cfg = useSettings.getState().settings;
    const excerpt = (displayArtifact.content || '').slice(0, 8000);
    const prompt = `Edit and refine artifact "${displayArtifact.title || displayArtifact.kind}" (${displayArtifact.kind}):\n\n\`\`\`${displayArtifact.language || displayArtifact.kind}\n${excerpt}\n\`\`\``;

    const accepted = connection.sendFrame({
      type: 'user_message',
      task_id: taskId,
      message_id: newId(),
      session_id: targetSessionId,
      content: prompt,
      task: 'fast_chat',
      thinking_mode: cfg.thinking_mode,
      operation: 'canvas_edit',
    });
    if (!accepted) {
      toast.error('Message queue is full. Reconnect before editing this artifact in chat.');
      return;
    }
    useRuns.getState().setActiveTaskId(taskId, targetSessionId);
    setView('chat');
    toast.ok('Sent artifact to chat for canvas editing');
  };

  const isCanvasEditable = ['markdown', 'code', 'html'].includes(displayArtifact.kind);

  return (
    <div
      className={`flex h-full min-h-0 flex-col bg-canvas ${
        fullscreen ? 'fixed inset-0 z-50 bg-canvas' : ''
      }`}
    >
      {currentArtifacts.length > 1 && (
        <div
          role="tablist"
          aria-label="Message artifacts"
          className="flex border-b border-line bg-panel p-1.5 overflow-x-auto gap-1"
        >
          {currentArtifacts.map((art, idx) => (
            <button
              key={art.id}
              type="button"
              role="tab"
              aria-selected={activeTabIdx === idx}
              onClick={() => {
                setActiveTabIdx(idx);
                setSelectedArtifactId(art.id);
                setShowAllContent(false);
              }}
              className={`flex items-center gap-1.5 rounded px-2.5 py-1 text-xs whitespace-nowrap transition-colors cursor-pointer ${
                activeTabIdx === idx
                  ? 'bg-raised font-semibold text-ink shadow-sm'
                  : 'text-ink-dim hover:bg-raised/60 hover:text-ink'
              }`}
            >
              {getArtifactKindIcon(art.kind)}
              <span>{art.title || art.kind}</span>
            </button>
          ))}
        </div>
      )}

      <ArtifactToolbar
        artifact={displayArtifact}
        copied={copied}
        fullscreen={fullscreen}
        isCanvasEditable={isCanvasEditable}
        isDownloadable={isDownloadable}
        isTooLarge={isTooLarge}
        showAllContent={showAllContent}
        onCanvasEdit={() => void handleCanvasEdit()}
        onCopy={() => void handleCopy()}
        onDownload={() => triggerArtifactDownload(displayArtifact)}
        onToggleFullscreen={() => setFullscreen((f) => !f)}
        onToggleShowAll={() => setShowAllContent((s) => !s)}
      />

      <div className="min-h-0 flex-1 overflow-hidden">
        {displayArtifact.kind === 'html' && <HtmlViewer artifact={displayArtifact} />}
        {(displayArtifact.kind === 'code' || displayArtifact.kind === 'log') && (
          <CodeViewer artifact={displayArtifact} />
        )}
        {displayArtifact.kind === 'diff' && <DiffViewer artifact={displayArtifact} />}
        {displayArtifact.kind === 'json' && <JsonViewerWrapper artifact={displayArtifact} />}
        {displayArtifact.kind === 'table' && <TableViewer artifact={displayArtifact} />}
        {(displayArtifact.kind === 'markdown' || displayArtifact.kind === 'document') && (
          <MarkdownViewer artifact={displayArtifact} />
        )}
        {(displayArtifact.kind === 'image' ||
          displayArtifact.kind === 'video' ||
          displayArtifact.kind === 'audio' ||
          displayArtifact.kind === 'pdf') && <MediaViewer artifact={displayArtifact} />}
        {displayArtifact.kind === 'chart' && (
          <Suspense fallback={<div className="p-4 text-xs text-ink-dim">Loading chart...</div>}>
            <LazyChartViewer artifact={displayArtifact} />
          </Suspense>
        )}
        {displayArtifact.kind === 'diagram' && (
          <Suspense fallback={<div className="p-4 text-xs text-ink-dim">Loading diagram engine...</div>}>
            <LazyDiagramViewer artifact={displayArtifact} />
          </Suspense>
        )}
      </div>
    </div>
  );
}

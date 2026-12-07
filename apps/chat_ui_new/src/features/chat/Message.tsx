/**
 * Message — renders user, assistant, or system conversation entry, with variant switching (< 1 / N >).
 * Spec: UI_SPEC.md 5.2.
 */
import { useEffect, useState } from 'react';
import {
  AlertTriangle,
  Bot,
  Check,
  ChevronLeft,
  ChevronRight,
  Copy,
  FileText,
  RotateCcw,
  SlidersHorizontal,
  Sparkles,
} from 'lucide-react';
import type { SessionMessage } from '../../protocol/types';
import { copyToClipboard } from '../../lib/clipboard';
import { formatDurationMs } from '../../lib/time';
import { useUi } from '../../state/ui';
import { getDefaultVariantIndex } from './chatHelpers';
import { Markdown } from '../../components/Markdown';
import { RelativeTime } from '../../components/RelativeTime';
import { IconButton } from '../../components/IconButton';
import { Badge } from '../../components/Badge';
import { Button } from '../../components/Button';

export interface MessageProps {
  message: SessionMessage;
  variants?: SessionMessage[];
  isLastAssistant?: boolean;
  isRunning?: boolean;
  onSelectSuggestion?: (suggestion: string) => void;
  onRegenerate?: (message: SessionMessage) => void;
}

export function Message({
  message,
  variants,
  isLastAssistant = false,
  isRunning = false,
  onSelectSuggestion,
  onRegenerate,
}: MessageProps) {
  const variantList = variants && variants.length > 0 ? variants : [message];
  const defaultIdx = getDefaultVariantIndex(variantList);
  const latestVariantId = variantList[variantList.length - 1]?.id ?? message.id;

  const [selectedIdx, setSelectedIdx] = useState(defaultIdx);
  const [copied, setCopied] = useState(false);
  const { toggleInspector, setInspectorTab, setSelectedMessage } = useUi();

  useEffect(() => {
    setSelectedIdx(defaultIdx);
  }, [defaultIdx, variantList.length, latestVariantId]);

  const safeIdx = Math.min(Math.max(0, selectedIdx), variantList.length - 1);
  const activeMessage = variantList[safeIdx] ?? message;

  const isUser = activeMessage.role === 'user';
  const isSystem = activeMessage.role === 'system';

  async function handleCopy() {
    if (await copyToClipboard(activeMessage.content)) {
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    }
  }

  function handleInspect() {
    setSelectedMessage(activeMessage);
    setInspectorTab('trace');
    if (typeof window !== 'undefined' && window.innerWidth >= 1280) {
      if (!useUi.getState().inspectorOpen) {
        toggleInspector();
      }
    }
  }

  if (isSystem) {
    const isErrNotice = Boolean(activeMessage.metadata?.error);
    return (
      <div
        role={isErrNotice ? 'alert' : 'status'}
        className="flex flex-wrap items-center gap-2 p-2.5 rounded-md bg-panel border border-line text-xs text-ink-dim max-w-[var(--measure)] mx-auto my-2"
      >
        {isErrNotice ? (
          <AlertTriangle size={14} className="text-danger shrink-0" />
        ) : (
          <Bot size={14} className="text-accent shrink-0" />
        )}
        <span className="flex-1">{activeMessage.content}</span>
        {isErrNotice && onRegenerate && (
          <Button
            variant="ghost"
            size="sm"
            disabled={isRunning}
            onClick={() => onRegenerate(activeMessage)}
            className="h-7 shrink-0 text-danger"
            leftIcon={<RotateCcw size={12} />}
          >
            Retry
          </Button>
        )}
        <RelativeTime date={activeMessage.created_at} className="text-[10px]" />
      </div>
    );
  }

  if (isUser) {
    const atts = activeMessage.metadata?.attachments || [];
    return (
      <div className="flex flex-col items-end gap-1.5 max-w-[var(--measure)] w-full mx-auto my-2 self-end">
        {atts.length > 0 && (
          <div className="flex flex-wrap justify-end gap-1.5 max-w-[85%]">
            {atts.map((a, idx) => (
              <Badge key={a.id || idx} variant="default" size="sm">
                <span className="inline-flex items-center gap-1">
                  <FileText size={11} />
                  {a.name}
                </span>
              </Badge>
            ))}
          </div>
        )}
        <div className="bg-raised border border-line rounded-lg px-4 py-2.5 max-w-[85%] text-ink text-sm leading-relaxed shadow-sm">
          <p className="whitespace-pre-wrap break-words">{activeMessage.content}</p>
        </div>
        <div className="px-1 text-[10px] text-ink-faint">
          <RelativeTime date={activeMessage.created_at} />
        </div>
      </div>
    );
  }

  const suggestions = activeMessage.metadata?.suggestions || [];
  const latencyMs =
    typeof activeMessage.metadata?.latency_ms === 'number'
      ? activeMessage.metadata.latency_ms
      : undefined;
  const hasMultipleVariants = variantList.length > 1;

  return (
    <div className="flex flex-col gap-2 max-w-[var(--measure)] w-full mx-auto my-4 text-ink">
      <div className="min-w-0">
        <Markdown content={activeMessage.content} />
      </div>

      <div className="flex items-center justify-between gap-3 pt-1 border-t border-line/40 text-[11px] text-ink-faint">
        <div className="flex items-center gap-2.5">
          {activeMessage.metadata?.model && (
            <span className="font-mono text-ink-dim">{activeMessage.metadata.model}</span>
          )}
          {latencyMs !== undefined && latencyMs > 0 && (
            <span className="font-mono text-ink-faint">{formatDurationMs(latencyMs)}</span>
          )}
          <RelativeTime date={activeMessage.created_at} />
        </div>

        <div className="flex items-center gap-1">
          {hasMultipleVariants && (
            <div className="mr-1 inline-flex items-center gap-0.5 rounded border border-line bg-panel px-1 py-0.5 text-[11px] text-ink-dim">
              <IconButton
                label="Previous variant"
                size="sm"
                disabled={safeIdx <= 0}
                onClick={() => setSelectedIdx((i) => Math.max(0, i - 1))}
                className="h-5 w-5"
              >
                <ChevronLeft size={12} />
              </IconButton>
              <span aria-live="polite" className="min-w-[2.5rem] text-center font-mono text-[10px] text-ink">
                {safeIdx + 1} / {variantList.length}
              </span>
              <IconButton
                label="Next variant"
                size="sm"
                disabled={safeIdx >= variantList.length - 1}
                onClick={() => setSelectedIdx((i) => Math.min(variantList.length - 1, i + 1))}
                className="h-5 w-5"
              >
                <ChevronRight size={12} />
              </IconButton>
            </div>
          )}

          <IconButton
            label={copied ? 'Copied text' : 'Copy message'}
            size="sm"
            onClick={handleCopy}
            className="h-6 w-6"
          >
            {copied ? <Check size={12} className="text-ok" /> : <Copy size={12} />}
          </IconButton>

          {onRegenerate && (
            <IconButton
              label="Regenerate response"
              size="sm"
              disabled={isRunning}
              onClick={() => onRegenerate(activeMessage)}
              className="h-6 w-6"
            >
              <RotateCcw size={12} />
            </IconButton>
          )}

          <IconButton
            label="Inspect execution trace"
            size="sm"
            onClick={handleInspect}
            className="h-6 w-6"
          >
            <SlidersHorizontal size={12} />
          </IconButton>
        </div>
      </div>

      {isLastAssistant && suggestions.length > 0 && onSelectSuggestion && (
        <div className="flex flex-wrap gap-1.5 pt-2">
          {suggestions.slice(0, 4).map((sug, idx) => (
            <button
              key={idx}
              type="button"
              onClick={() => onSelectSuggestion(sug)}
              className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full border border-line bg-panel hover:bg-raised text-xs text-ink-dim hover:text-ink transition-colors cursor-pointer text-left"
            >
              <Sparkles size={11} className="text-accent shrink-0" />
              <span className="truncate max-w-xs">{sug}</span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

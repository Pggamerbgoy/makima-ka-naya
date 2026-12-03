/**
 * Message — renders user, assistant, or system conversation entry.
 * Spec: UI_SPEC.md 5.2.
 */
import { useState } from 'react';
import {
  AlertTriangle,
  Bot,
  Check,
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
import { Markdown } from '../../components/Markdown';
import { RelativeTime } from '../../components/RelativeTime';
import { IconButton } from '../../components/IconButton';
import { Badge } from '../../components/Badge';
import { Button } from '../../components/Button';

export interface MessageProps {
  message: SessionMessage;
  isLastAssistant?: boolean;
  onSelectSuggestion?: (suggestion: string) => void;
  onRegenerate?: (message: SessionMessage) => void;
}

export function Message({
  message,
  isLastAssistant = false,
  onSelectSuggestion,
  onRegenerate,
}: MessageProps) {
  const [copied, setCopied] = useState(false);
  const { toggleInspector, setInspectorTab, setSelectedMessage } = useUi();

  const isUser = message.role === 'user';
  const isSystem = message.role === 'system';

  async function handleCopy() {
    if (await copyToClipboard(message.content)) {
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    }
  }

  function handleInspect() {
    setSelectedMessage(message);
    setInspectorTab('trace');
    if (typeof window !== 'undefined' && window.innerWidth >= 1280) {
      if (!useUi.getState().inspectorOpen) {
        toggleInspector();
      }
    }
  }

  if (isSystem) {
    const isErrNotice = Boolean(message.metadata?.error);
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
        <span className="flex-1">{message.content}</span>
        {isErrNotice && onRegenerate && (
          <Button
            variant="ghost"
            size="sm"
            onClick={() => onRegenerate(message)}
            className="h-7 shrink-0 text-danger"
            leftIcon={<RotateCcw size={12} />}
          >
            Retry
          </Button>
        )}
        <RelativeTime date={message.created_at} className="text-[10px]" />
      </div>
    );
  }

  if (isUser) {
    const atts = message.metadata?.attachments || [];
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
          <p className="whitespace-pre-wrap break-words">{message.content}</p>
        </div>
        <div className="px-1 text-[10px] text-ink-faint">
          <RelativeTime date={message.created_at} />
        </div>
      </div>
    );
  }

  const suggestions = message.metadata?.suggestions || [];
  const latencyMs =
    typeof message.metadata?.latency_ms === 'number' ? message.metadata.latency_ms : undefined;

  return (
    <div className="flex flex-col gap-2 max-w-[var(--measure)] w-full mx-auto my-4 text-ink">
      <div className="min-w-0">
        <Markdown content={message.content} />
      </div>

      <div className="flex items-center justify-between gap-3 pt-1 border-t border-line/40 text-[11px] text-ink-faint">
        <div className="flex items-center gap-2.5">
          {message.metadata?.model && (
            <span className="font-mono text-ink-dim">{message.metadata.model}</span>
          )}
          {latencyMs !== undefined && latencyMs > 0 && (
            <span className="font-mono text-ink-faint">{formatDurationMs(latencyMs)}</span>
          )}
          <RelativeTime date={message.created_at} />
        </div>

        <div className="flex items-center gap-1">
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
              onClick={() => onRegenerate(message)}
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

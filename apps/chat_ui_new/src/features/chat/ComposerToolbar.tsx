import { type RefObject } from 'react';
import { Brain, Paperclip, Send, Square, Zap } from 'lucide-react';
import clsx from 'clsx';
import { Badge } from '../../components/Badge';
import { Button } from '../../components/Button';
import type { Backend, ThinkingMode } from '../../protocol/types';
import { MAX_ATTACHMENTS } from './attachments';
import { VoiceControls } from './VoiceControls';

interface ComposerToolbarProps {
  fileInputRef: RefObject<HTMLInputElement>;
  attachmentCount: number;
  onFilesSelected: (files: FileList) => void;
  taskMode: 'fast_chat' | 'deep_reasoning';
  onToggleTaskMode: () => void;
  thinkingMode: ThinkingMode;
  onCycleThinkingMode: () => void;
  backends: Backend[];
  selectedBackend: string;
  onSelectBackend: (id: string) => void;
  charCount: number;
  isOverCharWarn: boolean;
  isRunning: boolean;
  canSend: boolean;
  onSend: () => void;
  onCancel: () => void;
}

export function ComposerToolbar({
  fileInputRef,
  attachmentCount,
  onFilesSelected,
  taskMode,
  onToggleTaskMode,
  thinkingMode,
  onCycleThinkingMode,
  backends,
  selectedBackend,
  onSelectBackend,
  charCount,
  isOverCharWarn,
  isRunning,
  canSend,
  onSend,
  onCancel,
}: ComposerToolbarProps) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-line/40 mt-1">
      <div className="flex flex-wrap items-center gap-1.5">
        <input
          ref={fileInputRef}
          type="file"
          multiple
          className="hidden"
          aria-hidden="true"
          onChange={(e) => {
            if (e.target.files?.length) onFilesSelected(e.target.files);
            e.target.value = '';
          }}
        />
        <button
          type="button"
          aria-label="Attach text files"
          title={`Attach text files (max ${MAX_ATTACHMENTS})`}
          onClick={() => fileInputRef.current?.click()}
          disabled={attachmentCount >= MAX_ATTACHMENTS}
          className="inline-flex items-center gap-1 px-2 py-1 rounded text-xs text-ink-dim hover:bg-panel hover:text-ink disabled:opacity-40 cursor-pointer"
        >
          <Paperclip size={12} />
        </button>

        <button
          type="button"
          onClick={onToggleTaskMode}
          className={clsx(
            'inline-flex items-center gap-1 px-2 py-1 rounded text-xs transition-colors cursor-pointer',
            taskMode === 'deep_reasoning'
              ? 'bg-accent/15 text-accent font-medium'
              : 'text-ink-dim hover:bg-panel',
          )}
        >
          {taskMode === 'deep_reasoning' ? <Brain size={12} /> : <Zap size={12} />}
          <span>{taskMode === 'deep_reasoning' ? 'Deep' : 'Fast'}</span>
        </button>

        <button
          type="button"
          onClick={onCycleThinkingMode}
          className="text-ink-dim hover:bg-panel px-2 py-1 rounded text-xs transition-colors cursor-pointer"
        >
          Thinking: <span className="font-mono text-ink capitalize">{thinkingMode}</span>
        </button>

        {backends.length > 0 && (
          <select
            aria-label="Model backend"
            value={selectedBackend}
            onChange={(e) => onSelectBackend(e.target.value)}
            className="h-6 max-w-[150px] truncate rounded border border-line bg-panel px-1.5 text-[11px] text-ink-dim focus:border-accent focus:outline-none"
          >
            <option value="">Backend: Auto</option>
            {backends.map((b) => (
              <option key={b.id} value={b.id} disabled={!b.available}>
                {b.id} ({b.available ? b.model : 'unavailable'})
              </option>
            ))}
          </select>
        )}

        {isOverCharWarn && (
          <Badge variant="warn" size="sm">
            Character warning ({charCount.toLocaleString()}/100k)
          </Badge>
        )}
      </div>

      <div className="flex items-center gap-2">
        <VoiceControls variant="composer" />
        {isRunning ? (
          <Button variant="danger" size="sm" onClick={onCancel} className="h-7 px-2.5 text-xs">
            <Square size={11} className="fill-current" />
            <span>Cancel</span>
          </Button>
        ) : (
          <Button
            variant="primary"
            size="sm"
            disabled={!canSend}
            onClick={onSend}
            className="h-7 px-2.5 text-xs"
          >
            <Send size={12} />
            <span>Send</span>
          </Button>
        )}
      </div>
    </div>
  );
}

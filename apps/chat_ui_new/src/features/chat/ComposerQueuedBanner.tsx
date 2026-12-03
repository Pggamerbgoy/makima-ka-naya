import { type ComposerSendRequest } from './Composer';

interface ComposerQueuedBannerProps {
  queuedContent: string;
  isSameSession: boolean;
  onClear: () => void;
}

export type { ComposerSendRequest };

export function ComposerQueuedBanner({
  queuedContent,
  isSameSession,
  onClear,
}: ComposerQueuedBannerProps) {
  return (
    <div className="flex items-center justify-between px-3 py-1.5 rounded bg-raised border border-line text-xs text-ink-dim">
      <span className="min-w-0 truncate">
        {isSameSession ? 'Queued next message' : 'Queued for another chat'}: &ldquo;
        {queuedContent.slice(0, 60)}
        {queuedContent.length > 60 ? '…' : ''}&rdquo;
      </span>
      <button
        type="button"
        onClick={onClear}
        className="text-danger hover:underline text-[11px] cursor-pointer"
      >
        Clear
      </button>
    </div>
  );
}

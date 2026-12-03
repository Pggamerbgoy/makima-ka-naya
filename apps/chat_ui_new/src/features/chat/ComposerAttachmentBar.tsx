import { X } from 'lucide-react';
import { Badge } from '../../components/Badge';
import { formatBytes, type StagedAttachment } from './attachments';

interface ComposerAttachmentBarProps {
  attachments: StagedAttachment[];
  onRemove: (attachmentId: string) => void;
}

export function ComposerAttachmentBar({
  attachments,
  onRemove,
}: ComposerAttachmentBarProps) {
  if (attachments.length === 0) return null;

  return (
    <div className="flex flex-wrap gap-1.5">
      {attachments.map((att) => (
        <div
          key={att.payload.id}
          className="inline-flex items-center gap-1.5 rounded border border-line bg-raised px-2 py-1 text-xs text-ink"
        >
          <span className="truncate max-w-[160px] font-medium">{att.payload.name}</span>
          <span className="text-[10px] text-ink-faint">{formatBytes(att.payload.size)}</span>
          {att.truncated && (
            <Badge variant="warn" size="sm">
              truncated
            </Badge>
          )}
          <button
            type="button"
            aria-label={`Remove ${att.payload.name}`}
            onClick={() => onRemove(att.payload.id)}
            className="text-ink-faint hover:text-danger cursor-pointer"
          >
            <X size={12} />
          </button>
        </div>
      ))}
    </div>
  );
}

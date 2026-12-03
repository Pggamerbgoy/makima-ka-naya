import { useState } from 'react';
import { Copy, Check, FileText } from 'lucide-react';
import { Button } from '../../../components/Button';
import { Markdown } from '../../../components/Markdown';
import { toast } from '../../../components/toast';
import { copyToClipboard } from '../../../lib/clipboard';
import type { Artifact } from '../../../protocol/types';

interface MarkdownViewerProps {
  artifact: Artifact;
}

export function MarkdownViewer({ artifact }: MarkdownViewerProps) {
  const [copied, setCopied] = useState(false);
  const content = artifact.content || '';

  const handleCopy = async () => {
    if (await copyToClipboard(content)) {
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } else {
      toast.error('Clipboard access is unavailable');
    }
  };

  return (
    <div className="flex h-full min-h-0 flex-col bg-canvas">
      {/* Controls */}
      <div className="flex items-center justify-between border-b border-line bg-panel px-3 py-2 text-xs">
        <span className="flex items-center gap-1.5 text-ink-dim">
          <FileText className="h-3.5 w-3.5" />
          {artifact.kind === 'document' ? 'Document' : 'Sanitized Markdown'}
        </span>
        <Button
          variant="ghost"
          size="sm"
          onClick={() => void handleCopy()}
          leftIcon={copied ? <Check className="h-3.5 w-3.5 text-ok" /> : <Copy className="h-3.5 w-3.5" />}
        >
          {copied ? 'Copied' : 'Copy'}
        </Button>
      </div>

      {/* Rendered markdown */}
      <div className="min-h-0 flex-1 overflow-auto p-4">
        <article className="prose prose-sm max-w-none text-ink">
          <Markdown content={content} />
        </article>
      </div>
    </div>
  );
}

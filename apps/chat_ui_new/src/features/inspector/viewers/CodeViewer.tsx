import { useState } from 'react';
import { Copy, Check, WrapText } from 'lucide-react';
import { Button } from '../../../components/Button';
import { copyToClipboard } from '../../../lib/clipboard';
import type { Artifact } from '../../../protocol/types';

interface CodeViewerProps {
  artifact: Artifact;
}

export function CodeViewer({ artifact }: CodeViewerProps) {
  const [wrap, setWrap] = useState(false);
  const [copied, setCopied] = useState(false);

  const content = artifact.content || '';
  const lines = content.split('\n');

  const handleCopy = async () => {
    if (await copyToClipboard(content)) {
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    }
  };

  return (
    <div className="flex h-full min-h-0 flex-col bg-canvas">
      <div className="flex items-center justify-between border-b border-line bg-panel px-3 py-2 text-xs">
        <div className="flex items-center gap-2">
          {artifact.language && (
            <span className="rounded bg-raised px-2 py-0.5 text-xs font-mono font-medium text-ink">
              {artifact.language}
            </span>
          )}
          <span className="text-ink-dim">{lines.length} lines</span>
        </div>
        <div className="flex items-center gap-2">
          <Button
            variant="ghost"
            size="sm"
            onClick={() => setWrap((w) => !w)}
            leftIcon={<WrapText className="h-3.5 w-3.5" />}
          >
            {wrap ? 'No wrap' : 'Wrap lines'}
          </Button>
          <Button
            variant="ghost"
            size="sm"
            onClick={() => void handleCopy()}
            leftIcon={copied ? <Check className="h-3.5 w-3.5 text-ok" /> : <Copy className="h-3.5 w-3.5" />}
          >
            {copied ? 'Copied' : 'Copy'}
          </Button>
        </div>
      </div>

      {/* Per-row CSS grid keeps line numbers aligned even when lines wrap */}
      <div className="min-h-0 flex-1 overflow-auto p-2 font-mono text-xs">
        <div className={wrap ? 'w-full' : 'min-w-max'}>
          {lines.map((line, idx) => (
            <div key={idx} className="grid grid-cols-[3rem_minmax(0,1fr)] items-start leading-5">
              <span className="select-none pr-3 text-right text-ink-dim/50 border-r border-line">
                {idx + 1}
              </span>
              <span
                className={`pl-3 text-ink ${
                  wrap ? 'whitespace-pre-wrap break-words' : 'whitespace-pre'
                }`}
              >
                {line || ' '}
              </span>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

import { useMemo, useState } from 'react';
import { Copy, Check } from 'lucide-react';
import { Button } from '../../../components/Button';
import { JsonViewer } from '../../../components/JsonViewer';
import { toast } from '../../../components/toast';
import { copyToClipboard } from '../../../lib/clipboard';
import type { Artifact } from '../../../protocol/types';

interface JsonViewerWrapperProps {
  artifact: Artifact;
}

export function JsonViewerWrapper({ artifact }: JsonViewerWrapperProps) {
  const [copied, setCopied] = useState(false);

  const parsedData = useMemo(() => {
    if (artifact.data !== undefined) return artifact.data;
    if (artifact.content) {
      try {
        return JSON.parse(artifact.content);
      } catch {
        return { raw: artifact.content, parseError: 'Invalid JSON string' };
      }
    }
    return null;
  }, [artifact.data, artifact.content]);

  const handleCopy = async () => {
    const text =
      typeof parsedData === 'string'
        ? parsedData
        : JSON.stringify(parsedData, null, 2);
    if (await copyToClipboard(text)) {
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } else {
      toast.error('Clipboard access is unavailable');
    }
  };

  return (
    <div className="flex h-full min-h-0 flex-col bg-canvas">
      {/* Toolbar */}
      <div className="flex items-center justify-between border-b border-line bg-panel px-3 py-2 text-xs">
        <span className="text-ink-dim">Collapsible JSON Inspector</span>
        <Button
          variant="ghost"
          size="sm"
          onClick={() => void handleCopy()}
          leftIcon={copied ? <Check className="h-3.5 w-3.5 text-ok" /> : <Copy className="h-3.5 w-3.5" />}
        >
          {copied ? 'Copied' : 'Copy JSON'}
        </Button>
      </div>

      {/* JSON Viewer */}
      <div className="min-h-0 flex-1 overflow-auto p-3">
        <div className="rounded border border-line bg-panel p-3">
          <JsonViewer data={parsedData} />
        </div>
      </div>
    </div>
  );
}

import { useState } from 'react';
import { Download, ShieldAlert } from 'lucide-react';
import { Button } from '../../../components/Button';
import { Switch } from '../../../components/Switch';
import type { Artifact } from '../../../protocol/types';

interface HtmlViewerProps {
  artifact: Artifact;
}

export function HtmlViewer({ artifact }: HtmlViewerProps) {
  const [runScripts, setRunScripts] = useState(false);
  const content = artifact.content || '';
  const title = artifact.title || 'HTML Preview';

  // Strict sandbox: empty string (scripts disabled) or 'allow-scripts' only.
  const sandboxPolicy = runScripts ? 'allow-scripts' : '';

  const handleDownload = () => {
    const blob = new Blob([content], { type: 'text/html;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${title.toLowerCase().replace(/[^a-z0-9]+/g, '-') || 'preview'}.html`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
  };

  return (
    <div className="flex h-full min-h-0 flex-col bg-canvas">
      {/* Controls bar */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line bg-panel px-3 py-2 text-xs">
        <div className="flex items-center gap-3">
          <Switch
            checked={runScripts}
            onChange={setRunScripts}
            label="Run scripts"
          />
          {runScripts && (
            <span className="flex items-center gap-1 text-warn">
              <ShieldAlert className="h-3.5 w-3.5" />
              Scripts active (sandboxed)
            </span>
          )}
        </div>
        <Button variant="ghost" size="sm" onClick={handleDownload} leftIcon={<Download className="h-3.5 w-3.5" />}>
          Download HTML
        </Button>
      </div>

      {/* Sandboxed iframe */}
      <div className="relative min-h-0 flex-1 overflow-hidden p-2">
        <iframe
          key={sandboxPolicy}
          sandbox={sandboxPolicy}
          referrerPolicy="no-referrer"
          srcDoc={content}
          title={title}
          className="h-full w-full rounded border border-line bg-canvas"
        />
      </div>
    </div>
  );
}

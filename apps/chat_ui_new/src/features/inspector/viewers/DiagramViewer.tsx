import { useEffect, useState } from 'react';
import { AlertCircle, Copy, Check } from 'lucide-react';
import { Button } from '../../../components/Button';
import { copyToClipboard } from '../../../lib/clipboard';
import type { Artifact } from '../../../protocol/types';

interface DiagramViewerProps {
  artifact: Artifact;
}

export function DiagramViewer({ artifact }: DiagramViewerProps) {
  const [svgHtml, setSvgHtml] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [copied, setCopied] = useState(false);

  const content = artifact.content || '';

  useEffect(() => {
    let active = true;

    async function renderMermaid() {
      if (!content.trim()) {
        setError('No diagram source provided.');
        setLoading(false);
        return;
      }

      setLoading(true);
      setError(null);

      try {
        // Dynamic import of mermaid (lazy-loaded per AC 8)
        const mermaidModule = await import('mermaid');
        const mermaid = mermaidModule.default;

        const isDark =
          typeof document !== 'undefined' &&
          document.documentElement.dataset.theme !== 'light';

        mermaid.initialize({
          startOnLoad: false,
          securityLevel: 'strict',
          theme: isDark ? 'dark' : 'neutral',
        });

        const id = `mermaid-svg-${Date.now()}-${Math.floor(Math.random() * 1000)}`;
        const { svg } = await mermaid.render(id, content);

        if (active) {
          setSvgHtml(svg);
          setLoading(false);
        }
      } catch (err: unknown) {
        if (active) {
          const msg = err instanceof Error ? err.message : 'Failed to parse Mermaid diagram syntax';
          setError(msg);
          setLoading(false);
        }
      }
    }

    renderMermaid();

    return () => {
      active = false;
    };
  }, [content]);

  const handleCopy = async () => {
    if (await copyToClipboard(content)) {
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    }
  };

  const iframeDoc = svgHtml
    ? `<!DOCTYPE html>
<html>
<head>
  <style>
    body {
      margin: 0;
      padding: 16px;
      display: flex;
      align-items: center;
      justify-content: center;
      min-height: 100vh;
      box-sizing: border-box;
      background: transparent;
      overflow: auto;
    }
    svg {
      max-width: 100%;
      height: auto;
      display: block;
    }
  </style>
</head>
<body>
  ${svgHtml}
</body>
</html>`
    : '';

  return (
    <div className="flex h-full min-h-0 flex-col bg-canvas">
      {/* Header toolbar */}
      <div className="flex items-center justify-between border-b border-line bg-panel px-3 py-2 text-xs">
        <span className="text-ink-dim">
          {error ? 'Diagram source (syntax error)' : 'Mermaid SVG diagram'}
        </span>
        <Button
          variant="ghost"
          size="sm"
          onClick={handleCopy}
          leftIcon={copied ? <Check className="h-3.5 w-3.5 text-ok" /> : <Copy className="h-3.5 w-3.5" />}
        >
          {copied ? 'Copied' : 'Copy source'}
        </Button>
      </div>

      {/* Main viewport */}
      <div className="min-h-0 flex-1 overflow-auto p-4 flex items-center justify-center">
        {loading && (
          <div className="flex flex-col items-center gap-2 text-ink-dim text-xs">
            <div className="h-5 w-5 animate-spin rounded-full border-2 border-line border-t-accent" />
            <span>Rendering diagram...</span>
          </div>
        )}

        {!loading && error && (
          <div className="flex w-full max-w-xl flex-col gap-3 rounded-lg border border-danger/30 bg-danger/5 p-4 text-xs">
            <div className="flex items-center gap-2 font-medium text-danger">
              <AlertCircle className="h-4 w-4" />
              <span>Diagram render failed: {error}</span>
            </div>
            <pre className="overflow-x-auto rounded border border-line bg-panel p-3 font-mono text-ink">
              {content}
            </pre>
          </div>
        )}

        {!loading && !error && svgHtml && (
          <iframe
            sandbox=""
            referrerPolicy="no-referrer"
            srcDoc={iframeDoc}
            title="Mermaid diagram"
            className="h-full w-full border-0 bg-canvas"
          />
        )}
      </div>
    </div>
  );
}

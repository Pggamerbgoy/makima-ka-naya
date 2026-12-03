import { useState } from 'react';
import { Eye, ShieldAlert, Download, FileText } from 'lucide-react';
import { Button } from '../../../components/Button';
import type { Artifact, ArtifactKind } from '../../../protocol/types';

interface MediaViewerProps {
  artifact: Artifact;
}

interface UrlSafetyResult {
  safe: boolean;
  remote: boolean;
}

function inspectMediaUrl(rawUrl: string, kind: ArtifactKind): UrlSafetyResult {
  const url = rawUrl.trim();
  if (!url) return { safe: false, remote: false };
  const lower = url.toLowerCase();

  if (lower.startsWith('javascript:') || lower.startsWith('vbscript:')) {
    return { safe: false, remote: false };
  }
  if (lower.startsWith('data:')) {
    if (kind === 'image') {
      return { safe: lower.startsWith('data:image/'), remote: false };
    }
    if (kind === 'pdf') {
      return { safe: lower.startsWith('data:application/pdf'), remote: false };
    }
    return {
      safe: lower.startsWith('data:audio/') || lower.startsWith('data:video/'),
      remote: false,
    };
  }
  if (lower.startsWith('blob:')) {
    return { safe: true, remote: false };
  }
  if (url.startsWith('/') || url.startsWith('./') || url.startsWith('../')) {
    return { safe: !url.startsWith('//'), remote: false };
  }

  try {
    const base = typeof window !== 'undefined' ? window.location.href : 'http://localhost';
    const parsed = new URL(url, base);
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
      return { safe: false, remote: false };
    }
    const isRemote =
      typeof window !== 'undefined' ? parsed.origin !== window.location.origin : true;
    return { safe: true, remote: isRemote };
  } catch {
    return { safe: false, remote: false };
  }
}

export function MediaViewer({ artifact }: MediaViewerProps) {
  const [allowRemote, setAllowRemote] = useState(false);
  const url = (artifact.url || '').trim();
  const title = artifact.title || 'Media artifact';
  const kind = artifact.kind;

  const { safe, remote } = inspectMediaUrl(url, kind);
  const isImageBlocked = kind === 'image' && safe && remote && !allowRemote;

  const handleDownload = () => {
    if (!url || !safe) return;
    const a = document.createElement('a');
    a.href = url;
    a.rel = 'noopener noreferrer';
    a.download = title.toLowerCase().replace(/[^a-z0-9.]+/g, '-') || 'media';
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
  };

  return (
    <div className="flex h-full min-h-0 flex-col items-center justify-center p-4">
      {url && !safe && (
        <div className="flex max-w-md flex-col items-center gap-2 rounded-lg border border-danger/30 bg-danger/10 p-4 text-center text-xs text-danger">
          <ShieldAlert className="h-6 w-6" />
          <p className="font-semibold">Unsafe media URL blocked</p>
          <p className="text-ink-dim">Only same-origin, blob:, http/https, or matching data URLs are permitted.</p>
        </div>
      )}

      {kind === 'video' && url && safe && (
        <video controls src={url} className="max-h-[500px] w-full rounded border border-line bg-panel shadow-sm">
          <track kind="captions" />
          Your browser does not support the video tag.
        </video>
      )}

      {kind === 'audio' && url && safe && (
        <div className="flex w-full max-w-md flex-col items-center gap-3 rounded-lg border border-line bg-panel p-6 shadow-sm">
          <p className="text-sm font-medium text-ink">{title}</p>
          <audio controls src={url} className="w-full">
            Your browser does not support the audio element.
          </audio>
        </div>
      )}

      {kind === 'pdf' && url && safe && (
        <div className="flex h-full w-full flex-col gap-2">
          <div className="flex items-center justify-between border-b border-line pb-2">
            <span className="flex items-center gap-2 text-xs text-ink-dim">
              <FileText className="h-4 w-4" /> {title}
            </span>
            <Button variant="ghost" size="sm" onClick={handleDownload} leftIcon={<Download className="h-3.5 w-3.5" />}>
              Download PDF
            </Button>
          </div>
          <iframe
            sandbox=""
            referrerPolicy="no-referrer"
            src={url}
            title={title}
            className="h-full min-h-[400px] w-full rounded border border-line bg-panel"
          />
        </div>
      )}

      {kind === 'image' && url && safe && (
        <div className="flex flex-col items-center gap-4">
          {isImageBlocked ? (
            <div className="flex max-w-md flex-col items-center gap-3 rounded-lg border border-line bg-panel p-6 text-center shadow-sm">
              <ShieldAlert className="h-8 w-8 text-warn" />
              <div>
                <p className="text-sm font-semibold text-ink">Remote image blocked</p>
                <p className="mt-1 text-xs text-ink-dim">
                  External images are blocked by default to prevent tracker beaconing.
                </p>
              </div>
              <Button
                variant="secondary"
                size="sm"
                onClick={() => setAllowRemote(true)}
                leftIcon={<Eye className="h-3.5 w-3.5" />}
              >
                Allow external image
              </Button>
            </div>
          ) : (
            <div className="relative flex flex-col items-center">
              <img
                src={url}
                alt={title}
                referrerPolicy="no-referrer"
                className="max-h-[500px] max-w-full rounded border border-line object-contain shadow-sm"
              />
              {remote && allowRemote && (
                <button
                  type="button"
                  onClick={() => setAllowRemote(false)}
                  className="mt-2 text-xs text-ink-dim hover:text-ink underline"
                >
                  Block remote image
                </button>
              )}
            </div>
          )}
        </div>
      )}

      {!url && (
        <div className="text-sm text-ink-dim">No media URL provided for this artifact.</div>
      )}
    </div>
  );
}

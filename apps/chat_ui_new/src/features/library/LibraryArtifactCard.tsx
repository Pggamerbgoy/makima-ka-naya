import type { MouseEvent } from 'react';
import { Check, Copy, Download, ExternalLink } from 'lucide-react';
import { Badge } from '../../components/Badge';
import { IconButton } from '../../components/IconButton';
import type { Artifact } from '../../protocol/types';
import { getArtifactKindIcon } from '../inspector/ArtifactKindIcon';

interface LibraryArtifactCardProps {
  artifact: Artifact;
  copied: boolean;
  onOpen: (artifact: Artifact) => void;
  onCopy: (artifact: Artifact, e: MouseEvent) => void;
  onDownload: (artifact: Artifact, e: MouseEvent) => void;
}

export function LibraryArtifactGridCard({
  artifact,
  copied,
  onOpen,
  onCopy,
  onDownload,
}: LibraryArtifactCardProps) {
  const label = artifact.title || `${artifact.kind} artifact`;
  return (
    <article className="group flex flex-col justify-between rounded-lg border border-line bg-panel p-3.5 shadow-sm transition-colors hover:border-accent/50 hover:bg-raised/70">
      <button
        type="button"
        onClick={() => onOpen(artifact)}
        aria-label={`Inspect ${label}`}
        className="flex min-h-24 w-full cursor-pointer flex-col text-left focus-visible:outline-2 focus-visible:outline-accent"
      >
        <div className="mb-2 flex items-center justify-between gap-2">
          <Badge variant="info" size="sm">
            <span className="flex items-center gap-1">
              {getArtifactKindIcon(artifact.kind)}
              {artifact.kind}
            </span>
          </Badge>
          {artifact.metadata?.fromContent === true && (
            <Badge variant="default" size="sm">
              from content
            </Badge>
          )}
        </div>
        <h2 className="line-clamp-1 font-semibold text-xs text-ink group-hover:text-accent">
          {label}
        </h2>
        <p className="mt-1 line-clamp-3 font-mono text-[11px] text-ink-dim whitespace-pre-wrap">
          {artifact.content || (artifact.url ? `URL: ${artifact.url}` : 'Structured artifact data')}
        </p>
      </button>

      <div className="mt-3 flex items-center justify-between border-t border-line/60 pt-2 text-xs">
        <span className="text-[10px] text-ink-dim">
          {artifact.language || (artifact.content ? `${artifact.content.length} chars` : 'Asset')}
        </span>
        <div className="flex items-center gap-1">
          <IconButton
            icon={copied ? <Check className="h-3 w-3 text-ok" /> : <Copy className="h-3 w-3" />}
            aria-label={`Copy ${label}`}
            size="sm"
            onClick={(e) => onCopy(artifact, e)}
          />
          {artifact.downloadable && (
            <IconButton
              icon={<Download className="h-3 w-3" />}
              aria-label={`Download ${label}`}
              size="sm"
              onClick={(e) => onDownload(artifact, e)}
            />
          )}
          <IconButton
            icon={<ExternalLink className="h-3 w-3" />}
            aria-label={`Inspect ${label}`}
            size="sm"
            onClick={() => onOpen(artifact)}
          />
        </div>
      </div>
    </article>
  );
}

export function LibraryArtifactListRow({
  artifact,
  copied,
  onOpen,
  onCopy,
  onDownload,
}: LibraryArtifactCardProps) {
  const label = artifact.title || `${artifact.kind} artifact`;
  return (
    <article className="group flex items-center justify-between gap-2 p-3 transition-colors hover:bg-raised">
      <button
        type="button"
        onClick={() => onOpen(artifact)}
        aria-label={`Inspect ${label}`}
        className="flex min-w-0 flex-1 cursor-pointer items-center gap-3 text-left focus-visible:outline-2 focus-visible:outline-accent"
      >
        <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded bg-raised text-ink">
          {getArtifactKindIcon(artifact.kind)}
        </div>
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <h2 className="truncate font-semibold text-xs text-ink group-hover:text-accent">
              {label}
            </h2>
            <Badge variant="default" size="sm">
              {artifact.kind}
            </Badge>
            {artifact.metadata?.fromContent === true && (
              <Badge variant="default" size="sm">
                from content
              </Badge>
            )}
          </div>
          <p className="truncate text-[11px] text-ink-dim">
            {artifact.content ? artifact.content.slice(0, 100) : artifact.url || 'Structured data'}
          </p>
        </div>
      </button>

      <div className="flex items-center gap-1">
        <IconButton
          icon={copied ? <Check className="h-3.5 w-3.5 text-ok" /> : <Copy className="h-3.5 w-3.5" />}
          aria-label={`Copy ${label}`}
          size="sm"
          onClick={(e) => onCopy(artifact, e)}
        />
        {artifact.downloadable && (
          <IconButton
            icon={<Download className="h-3.5 w-3.5" />}
            aria-label={`Download ${label}`}
            size="sm"
            onClick={(e) => onDownload(artifact, e)}
          />
        )}
      </div>
    </article>
  );
}

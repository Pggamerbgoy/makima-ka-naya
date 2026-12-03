import { Check, Copy, Download, Maximize2, Minimize2, SquarePen } from 'lucide-react';
import { Badge } from '../../components/Badge';
import { Button } from '../../components/Button';
import { IconButton } from '../../components/IconButton';
import type { Artifact } from '../../protocol/types';

interface ArtifactToolbarProps {
  artifact: Artifact;
  copied: boolean;
  fullscreen: boolean;
  isCanvasEditable: boolean;
  isDownloadable: boolean;
  isTooLarge: boolean;
  showAllContent: boolean;
  onCanvasEdit: () => void;
  onCopy: () => void;
  onDownload: () => void;
  onToggleFullscreen: () => void;
  onToggleShowAll: () => void;
}

export function ArtifactToolbar({
  artifact,
  copied,
  fullscreen,
  isCanvasEditable,
  isDownloadable,
  isTooLarge,
  showAllContent,
  onCanvasEdit,
  onCopy,
  onDownload,
  onToggleFullscreen,
  onToggleShowAll,
}: ArtifactToolbarProps) {
  return (
    <>
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line bg-panel px-3 py-2 text-xs">
        <div className="flex items-center gap-2">
          <Badge variant="info" size="sm">
            {artifact.kind}
          </Badge>
          <span className="font-semibold text-ink">{artifact.title || artifact.kind}</span>
          {artifact.metadata?.fromContent === true && (
            <Badge variant="default" size="sm">
              from content
            </Badge>
          )}
        </div>

        <div className="flex items-center gap-1">
          {isCanvasEditable && (
            <Button
              variant="ghost"
              size="sm"
              onClick={onCanvasEdit}
              leftIcon={<SquarePen className="h-3.5 w-3.5" />}
            >
              Edit in canvas
            </Button>
          )}

          <IconButton
            icon={copied ? <Check className="h-3.5 w-3.5 text-ok" /> : <Copy className="h-3.5 w-3.5" />}
            aria-label="Copy artifact content"
            size="sm"
            onClick={onCopy}
          />

          {isDownloadable && (
            <IconButton
              icon={<Download className="h-3.5 w-3.5" />}
              aria-label="Download artifact"
              size="sm"
              onClick={onDownload}
            />
          )}

          <IconButton
            icon={fullscreen ? <Minimize2 className="h-3.5 w-3.5" /> : <Maximize2 className="h-3.5 w-3.5" />}
            aria-label={fullscreen ? 'Exit fullscreen' : 'Enter fullscreen'}
            size="sm"
            onClick={onToggleFullscreen}
          />
        </div>
      </div>

      {isTooLarge && (
        <div className="flex items-center justify-between border-b border-warn/30 bg-warn/10 px-3 py-1.5 text-xs text-warn">
          <span>
            {showAllContent
              ? 'Displaying full content (over 200 KB)'
              : 'Content truncated to 200 KB for responsive rendering'}
          </span>
          <button
            type="button"
            onClick={onToggleShowAll}
            className="font-semibold underline hover:text-ink ml-2 cursor-pointer"
          >
            {showAllContent ? 'Truncate' : 'Show all'}
          </button>
        </div>
      )}
    </>
  );
}

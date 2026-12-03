import {
  Code,
  FileText,
  GitCompare,
  Image as ImageIcon,
  Layers,
  Music,
  Table as TableIcon,
  Video,
} from 'lucide-react';
import type { ArtifactKind } from '../../protocol/types';

export function getArtifactKindIcon(kind: ArtifactKind) {
  switch (kind) {
    case 'code':
    case 'log':
      return <Code className="h-3.5 w-3.5" />;
    case 'diff':
      return <GitCompare className="h-3.5 w-3.5" />;
    case 'html':
      return <Layers className="h-3.5 w-3.5" />;
    case 'image':
      return <ImageIcon className="h-3.5 w-3.5" />;
    case 'video':
      return <Video className="h-3.5 w-3.5" />;
    case 'audio':
      return <Music className="h-3.5 w-3.5" />;
    case 'table':
    case 'chart':
      return <TableIcon className="h-3.5 w-3.5" />;
    default:
      return <FileText className="h-3.5 w-3.5" />;
  }
}

import { useMemo, useState, type MouseEvent } from 'react';
import { Filter, LayoutGrid, List, Search, Sparkles } from 'lucide-react';
import { Dialog } from '../../components/Dialog';
import { Button } from '../../components/Button';
import { IconButton } from '../../components/IconButton';
import { toast } from '../../components/toast';
import { copyToClipboard } from '../../lib/clipboard';
import type { Artifact } from '../../protocol/types';
import { useArtifacts } from '../../state/artifacts';
import { useSessions } from '../../state/sessions';
import { useUi } from '../../state/ui';
import { ArtifactView } from '../inspector/ArtifactView';
import {
  getArtifactTextPayload,
  triggerArtifactDownload,
} from '../inspector/artifactHelpers';
import {
  LibraryArtifactGridCard,
  LibraryArtifactListRow,
} from './LibraryArtifactCard';

export function LibraryView() {
  const {
    artifacts,
    kindFilter,
    sessionFilter,
    searchQuery,
    viewMode,
    setKindFilter,
    setSessionFilter,
    setSearchQuery,
    setViewMode,
    setSelectedArtifactId,
  } = useArtifacts();

  const sessionIds = useSessions((s) => s.ids);
  const sessionsById = useSessions((s) => s.byId);
  const sessions = useMemo(
    () => (sessionIds || []).map((id) => sessionsById[id]).filter(Boolean),
    [sessionIds, sessionsById],
  );
  const { setInspectorTab, toggleInspector, inspectorOpen, setSelectedMessage } = useUi();

  const [previewArtifact, setPreviewArtifact] = useState<Artifact | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);

  const filtered = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return artifacts.filter((art) => {
      if (kindFilter !== 'all' && art.kind !== kindFilter) return false;
      if (sessionFilter !== 'all' && art.metadata?.sessionId !== sessionFilter) {
        return false;
      }
      if (q) {
        const titleMatch = (art.title || '').toLowerCase().includes(q);
        const contentMatch = (art.content || '').toLowerCase().includes(q);
        const kindMatch = art.kind.toLowerCase().includes(q);
        if (!titleMatch && !contentMatch && !kindMatch) return false;
      }
      return true;
    });
  }, [artifacts, kindFilter, sessionFilter, searchQuery]);
  const hasActiveFilters =
    searchQuery.trim().length > 0 || kindFilter !== 'all' || sessionFilter !== 'all';

  const clearFilters = () => {
    setSearchQuery('');
    setKindFilter('all');
    setSessionFilter('all');
  };

  const handleOpenArtifact = (art: Artifact) => {
    setSelectedMessage(null);
    setSelectedArtifactId(art.id);
    setInspectorTab('artifacts');
    const isDesktop = typeof window === 'undefined' || window.innerWidth >= 1280;
    if (isDesktop) {
      if (!inspectorOpen) toggleInspector();
    } else {
      setPreviewArtifact(art);
    }
  };

  const handleCopy = async (art: Artifact, e: MouseEvent) => {
    e.stopPropagation();
    const ok = await copyToClipboard(getArtifactTextPayload(art));
    if (ok) {
      setCopiedId(art.id);
      window.setTimeout(() => setCopiedId((curr) => (curr === art.id ? null : curr)), 1500);
    } else {
      toast.error('Could not copy this artifact');
    }
  };

  const handleDownload = (art: Artifact, e: MouseEvent) => {
    e.stopPropagation();
    triggerArtifactDownload(art);
  };

  return (
    <div className="flex h-full min-h-0 flex-col bg-canvas p-4 md:p-6">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-ink">Artifacts Library</h1>
          <p className="text-xs text-ink-dim">
            Browse, inspect, and export documents, snippets, tables, diagrams, and files.
          </p>
        </div>

        <div className="flex items-center gap-1 rounded-md border border-line bg-panel p-1">
          <IconButton
            icon={<LayoutGrid className="h-4 w-4" />}
            aria-label="Grid view"
            size="sm"
            variant={viewMode === 'grid' ? 'primary' : 'ghost'}
            onClick={() => setViewMode('grid')}
          />
          <IconButton
            icon={<List className="h-4 w-4" />}
            aria-label="List view"
            size="sm"
            variant={viewMode === 'list' ? 'primary' : 'ghost'}
            onClick={() => setViewMode('list')}
          />
        </div>
      </div>

      <div className="mb-4 flex flex-wrap items-center gap-2 rounded-lg border border-line bg-panel p-2">
        <div className="relative min-w-[200px] flex-1">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-dim" />
          <input
            type="text"
            aria-label="Search artifacts"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            placeholder="Search artifacts by title or content..."
            className="h-8 w-full rounded border border-line bg-canvas pl-8 pr-2 text-xs text-ink placeholder:text-ink-dim focus:border-accent focus:outline-none"
          />
        </div>

        <div className="flex items-center gap-2">
          <div className="flex items-center gap-1 text-xs text-ink-dim">
            <Filter className="h-3.5 w-3.5" />
            <span>Kind:</span>
          </div>
          <select
            aria-label="Filter by artifact kind"
            value={kindFilter}
            onChange={(e) => setKindFilter(e.target.value)}
            className="h-8 rounded border border-line bg-canvas px-2 text-xs text-ink focus:border-accent focus:outline-none"
          >
            <option value="all">All kinds</option>
            <option value="code">Code</option>
            <option value="markdown">Markdown</option>
            <option value="html">HTML</option>
            <option value="table">Table</option>
            <option value="chart">Chart</option>
            <option value="diagram">Diagram</option>
            <option value="image">Image</option>
            <option value="pdf">PDF</option>
            <option value="diff">Diff</option>
            <option value="json">JSON</option>
          </select>

          <select
            aria-label="Filter by session"
            value={sessionFilter}
            onChange={(e) => setSessionFilter(e.target.value)}
            className="h-8 max-w-[160px] truncate rounded border border-line bg-canvas px-2 text-xs text-ink focus:border-accent focus:outline-none"
          >
            <option value="all">All sessions</option>
            {sessions
              .filter((s): s is NonNullable<typeof s> => s !== undefined)
              .map((s) => (
                <option key={s.id} value={s.id}>
                  {s.title || s.id}
                </option>
              ))}
          </select>
        </div>
      </div>

      <div className="min-h-0 flex-1 overflow-auto">
        {filtered.length === 0 ? (
          <div className="flex min-h-48 flex-col items-center justify-center rounded-lg border border-dashed border-line bg-panel p-6 text-center">
            {hasActiveFilters ? (
              <>
                <Search className="mb-3 h-8 w-8 text-ink-dim/40" />
                <p className="text-sm font-semibold text-ink">No artifacts match these filters</p>
                <p className="mt-1.5 max-w-md text-xs text-ink-dim">
                  Try a different search or clear your filters to see all artifacts.
                </p>
                <Button className="mt-4" variant="secondary" size="sm" onClick={clearFilters}>
                  Clear filters
                </Button>
              </>
            ) : (
              <>
                <Sparkles className="mb-3 h-9 w-9 text-ink-dim/40" />
                <p className="text-sm font-semibold text-ink">No artifacts yet</p>
                <p className="mt-1.5 max-w-md text-xs text-ink-dim">
                  Create code, notes, charts, or files in a chat and they’ll appear here.
                </p>
              </>
            )}
          </div>
        ) : viewMode === 'grid' ? (
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {filtered.map((art) => (
              <LibraryArtifactGridCard
                key={art.id}
                artifact={art}
                copied={copiedId === art.id}
                onOpen={handleOpenArtifact}
                onCopy={(a, e) => void handleCopy(a, e)}
                onDownload={handleDownload}
              />
            ))}
          </div>
        ) : (
          <div className="divide-y divide-line rounded-lg border border-line bg-panel">
            {filtered.map((art) => (
              <LibraryArtifactListRow
                key={art.id}
                artifact={art}
                copied={copiedId === art.id}
                onOpen={handleOpenArtifact}
                onCopy={(a, e) => void handleCopy(a, e)}
                onDownload={handleDownload}
              />
            ))}
          </div>
        )}
      </div>

      <p className="mt-3 shrink-0 text-[11px] leading-relaxed text-ink-faint">
        Artifacts are kept in this browser session. After a reload, only artifacts detectable from
        chat content may return; artifact metadata is not currently saved in chat history.
      </p>

      {previewArtifact && (
        <Dialog
          open={!!previewArtifact}
          onClose={() => setPreviewArtifact(null)}
          title={previewArtifact.title || `${previewArtifact.kind} Artifact`}
        >
          <div className="h-[70vh] w-full min-w-[300px]">
            <ArtifactView />
          </div>
        </Dialog>
      )}
    </div>
  );
}

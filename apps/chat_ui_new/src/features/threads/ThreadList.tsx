/**
 * ThreadList — sidebar conversation history manager.
 * Spec: UI_SPEC.md 5.1, 10.
 * Header (New chat + debounced search), grouped timeline rows, 100-item windowing, and Up/Down keyboard nav.
 */
import { type KeyboardEvent, useEffect, useRef, useState } from 'react';
import { ChevronDown, ChevronRight, Plus, Search, WifiOff, X } from 'lucide-react';
import clsx from 'clsx';
import type { SessionSummary } from '../../protocol/types';
import { useSessions } from '../../state/sessions';
import { useUi } from '../../state/ui';
import { groupSessions } from './grouping';
import { ThreadRow } from './ThreadRow';
import { Button } from '../../components/Button';
import { Skeleton } from '../../components/Skeleton';
import { EmptyState } from '../../components/EmptyState';
import { ErrorState } from '../../components/ErrorState';
import { IconButton } from '../../components/IconButton';
import { Kbd } from '../../components/Kbd';

const THREAD_WINDOW_STEP = 100;

export function ThreadList() {
  const {
    byId,
    ids,
    loading,
    error,
    searchQuery,
    searching,
    searchError,
    loadSessions,
    search,
    createSession,
  } = useSessions();

  const { activeSessionId, setActiveSession, connection, threadsOpen, toggleThreads } = useUi();
  const [archivedExpanded, setArchivedExpanded] = useState(false);
  const [emptyExpanded, setEmptyExpanded] = useState(false);
  const [localQuery, setLocalQuery] = useState(searchQuery);
  const [visibleLimit, setVisibleLimit] = useState(THREAD_WINDOW_STEP);
  const searchInputRef = useRef<HTMLInputElement>(null);
  const debounceTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    loadSessions();
    return () => {
      if (debounceTimerRef.current) clearTimeout(debounceTimerRef.current);
    };
  }, [loadSessions]);

  function handleSearchChange(val: string) {
    setLocalQuery(val);
    if (debounceTimerRef.current) clearTimeout(debounceTimerRef.current);
    debounceTimerRef.current = setTimeout(() => {
      search(val);
    }, 250);
  }

  function handleClearSearch() {
    if (debounceTimerRef.current) clearTimeout(debounceTimerRef.current);
    setLocalQuery('');
    search('');
  }

  async function handleNewChat() {
    await createSession();
    window.requestAnimationFrame(() => {
      document.querySelector<HTMLTextAreaElement>('#chat-composer')?.focus();
    });
  }

  function handleSelectSession(id: string) {
    setActiveSession(id);
    if (typeof window !== 'undefined' && window.innerWidth < 1280 && threadsOpen) {
      toggleThreads();
    }
  }

  const allSessions: SessionSummary[] = ids
    .map((id) => byId[id])
    .filter((s): s is SessionSummary => Boolean(s));
  const collapseEmptySessions = !localQuery.trim();
  const isEmptyConversation = (session: SessionSummary) =>
    session.message_count === 0 && !session.preview?.trim();
  const emptySessions = collapseEmptySessions
    ? allSessions.filter(
        (session) =>
          isEmptyConversation(session) &&
          !session.archived &&
          !session.pinned &&
          session.id !== activeSessionId,
      )
    : [];
  const emptyIds = new Set(emptySessions.map((session) => session.id));
  const regularSessions = collapseEmptySessions
    ? allSessions.filter((session) => !emptyIds.has(session.id))
    : allSessions;
  const boundedSessions = regularSessions.slice(0, visibleLimit);
  const boundedEmptySessions = emptySessions.slice(0, visibleLimit);
  const hasMoreThreads =
    regularSessions.length > visibleLimit ||
    (emptyExpanded && emptySessions.length > visibleLimit);
  const groups = groupSessions(boundedSessions);

  const visibleSessions = groups.flatMap((g) => {
    if (g.key === 'archived' && !archivedExpanded) return [];
    return g.sessions;
  }).concat(emptyExpanded ? boundedEmptySessions : []);

  const remainingThreads = Math.max(regularSessions.length - visibleLimit, 0) +
    (emptyExpanded ? Math.max(emptySessions.length - visibleLimit, 0) : 0);

  function handleListKeyDown(e: KeyboardEvent<HTMLDivElement>) {
    if (visibleSessions.length === 0) return;
    if (e.target instanceof HTMLInputElement) return;
    const currentIndex = visibleSessions.findIndex((s) => s.id === activeSessionId);

    if (e.key === 'ArrowDown') {
      e.preventDefault();
      const nextIndex = currentIndex < visibleSessions.length - 1 ? currentIndex + 1 : 0;
      const target = visibleSessions[nextIndex];
      if (target) setActiveSession(target.id);
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      const prevIndex = currentIndex > 0 ? currentIndex - 1 : visibleSessions.length - 1;
      const target = visibleSessions[prevIndex];
      if (target) setActiveSession(target.id);
    }
  }

  return (
    <div
      onKeyDown={handleListKeyDown}
      className="flex flex-col h-full bg-panel text-ink select-none"
    >
      {connection === 'offline' && (
        <div
          role="status"
          className="flex items-center gap-2 px-3 py-1.5 bg-danger/10 border-b border-danger/20 text-xs text-danger"
        >
          <WifiOff size={13} className="shrink-0" />
          <span className="truncate">Offline — reconnect to create or change conversations.</span>
        </div>
      )}

      <div className="p-3 border-b border-line flex flex-col gap-2.5">
        <div className="flex items-center justify-between gap-2">
          <Button
            variant="primary"
            size="sm"
            onClick={handleNewChat}
            className="w-full justify-center"
          >
            <Plus size={14} />
            <span>New chat</span>
          </Button>
        </div>

        <div className="relative flex items-center">
          <Search size={13} className="absolute left-2.5 text-ink-faint pointer-events-none" />
          <input
            id="thread-search"
            ref={searchInputRef}
            type="text"
            aria-label="Search conversations"
            placeholder="Search chats..."
            value={localQuery}
            onChange={(e) => handleSearchChange(e.target.value)}
            className={clsx(
              'w-full pl-8 pr-16 py-1 text-xs rounded-md bg-raised border border-line text-ink',
              'placeholder:text-ink-faint focus:outline-none focus:border-accent focus:ring-1 focus:ring-accent',
            )}
          />
          <div className="absolute right-2 flex items-center gap-1">
            {localQuery ? (
              <IconButton
                label="Clear search"
                size="sm"
                onClick={handleClearSearch}
                className="h-5 w-5"
              >
                <X size={11} />
              </IconButton>
            ) : (
              <span className="hidden sm:inline-flex items-center gap-0.5 text-[10px] text-ink-faint pointer-events-none">
                <Kbd>⌘K</Kbd>
              </span>
            )}
          </div>
        </div>
      </div>

      <div className="flex-1 overflow-y-auto px-2 py-2 space-y-4">
        {loading && (
          <div className="space-y-2 px-1 pt-1">
            {Array.from({ length: 6 }).map((_, i) => (
              <div key={i} className="flex flex-col gap-1.5 p-2 rounded bg-raised/30">
                <Skeleton height="14px" width="65%" />
                <Skeleton height="10px" width="90%" />
              </div>
            ))}
          </div>
        )}

        {!loading && error && (
          <ErrorState
            title="Failed to load conversations"
            message={error}
            onRetry={loadSessions}
          />
        )}

        {searching && (
          <div role="status" className="flex items-center gap-2 px-3 py-2 text-xs text-ink-dim">
            <span className="h-3 w-3 animate-spin rounded-full border-2 border-line border-t-accent" />
            Searching conversations...
          </div>
        )}

        {!loading && !searching && searchError && (
          <ErrorState
            title="Search failed"
            message={searchError}
            onRetry={() => void search(searchQuery)}
          />
        )}

        {!loading && !searching && !searchError && !error && allSessions.length === 0 && !searchQuery && (
          <EmptyState
            title="No conversations yet"
            description="Start a new chat to interact with NEURIX AI tools and agents."
            action={
              <Button variant="secondary" size="sm" onClick={handleNewChat}>
                <Plus size={13} />
                <span>New chat</span>
              </Button>
            }
          />
        )}

        {!loading && !searching && !searchError && !error && allSessions.length === 0 && searchQuery && (
          <EmptyState
            title="No matches found"
            description={`No conversations matched "${searchQuery}".`}
            action={
              <Button variant="ghost" size="sm" onClick={handleClearSearch}>
                Clear search
              </Button>
            }
          />
        )}

        {!loading &&
          !searching &&
          !searchError &&
          !error &&
          groups.map((group) => {
            const isArchivedGroup = group.key === 'archived';
            return (
              <div key={group.key} className="space-y-1">
                {isArchivedGroup ? (
                  <button
                    type="button"
                    aria-expanded={archivedExpanded}
                    onClick={() => setArchivedExpanded((prev) => !prev)}
                    className="flex items-center gap-1 w-full px-2 py-1 text-[11px] font-semibold text-ink-faint uppercase tracking-wider hover:text-ink cursor-pointer"
                  >
                    {archivedExpanded ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
                    <span>{group.label}</span>
                    <span className="text-[10px] ml-auto">({group.sessions.length})</span>
                  </button>
                ) : (
                  <div className="px-2 py-1 text-[11px] font-semibold text-ink-faint uppercase tracking-wider">
                    {group.label}
                  </div>
                )}

                {(!isArchivedGroup || archivedExpanded) && (
                  <div className="space-y-0.5">
                    {group.sessions.map((session) => (
                      <ThreadRow
                        key={session.id}
                        session={session}
                        isActive={session.id === activeSessionId}
                        onSelect={() => handleSelectSession(session.id)}
                      />
                    ))}
                  </div>
                )}
              </div>
            );
          })}

        {!loading && !error && emptySessions.length > 0 && (
          <div className="space-y-1">
            <button
              type="button"
              aria-expanded={emptyExpanded}
              aria-controls="empty-conversation-list"
              onClick={() => setEmptyExpanded((prev) => !prev)}
              className="flex items-center gap-1 w-full px-2 py-1 text-[11px] font-semibold text-ink-faint uppercase tracking-wider hover:text-ink cursor-pointer"
            >
              {emptyExpanded ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
              <span>Empty conversations</span>
              <span className="text-[10px] ml-auto">({emptySessions.length})</span>
            </button>
            {emptyExpanded && (
              <div id="empty-conversation-list" className="space-y-0.5">
                {boundedEmptySessions.map((session) => (
                  <ThreadRow
                    key={session.id}
                    session={session}
                    isActive={session.id === activeSessionId}
                    onSelect={() => handleSelectSession(session.id)}
                  />
                ))}
              </div>
            )}
          </div>
        )}

        {!loading && !error && hasMoreThreads && (
          <div className="pt-2 text-center">
            <Button
              variant="ghost"
              size="sm"
              onClick={() => setVisibleLimit((v) => v + THREAD_WINDOW_STEP)}
            >
              Show older ({remainingThreads} remaining)
            </Button>
          </div>
        )}
      </div>
    </div>
  );
}

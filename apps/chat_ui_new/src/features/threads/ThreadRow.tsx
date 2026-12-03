/**
 * ThreadRow — single conversation entry in the sidebar.
 * Spec: UI_SPEC.md 5.1.
 * Active accent marker, 120-char clamped preview, relative time, pin marker,
 * inline rename (Enter/Escape/F2), button + right-click + Shift+F10 context menu, delete confirmation.
 */
import { type KeyboardEvent, useEffect, useRef, useState } from 'react';
import {
  Archive,
  ArchiveRestore,
  Download,
  EllipsisVertical,
  Pencil,
  Pin,
  PinOff,
  Trash2,
} from 'lucide-react';
import clsx from 'clsx';
import type { SessionSummary } from '../../protocol/types';
import { api } from '../../protocol/api';
import { useSessions } from '../../state/sessions';
import { Menu, type MenuItem } from '../../components/Menu';
import { IconButton } from '../../components/IconButton';
import { Dialog, DialogFooter } from '../../components/Dialog';
import { Button } from '../../components/Button';
import { RelativeTime } from '../../components/RelativeTime';
import { toast } from '../../components/toast';

export interface ThreadRowProps {
  session: SessionSummary;
  isActive: boolean;
  onSelect: () => void;
}

export function ThreadRow({ session, isActive, onSelect }: ThreadRowProps) {
  const { patchSession, deleteSession } = useSessions();
  const [isEditing, setIsEditing] = useState(false);
  const [editTitle, setEditTitle] = useState(session.title);
  const [menuOpen, setMenuOpen] = useState(false);
  const [deleteConfirmOpen, setDeleteConfirmOpen] = useState(false);
  const [isDeleting, setIsDeleting] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const rowRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    setEditTitle(session.title);
  }, [session.title]);

  useEffect(() => {
    if (isEditing) {
      inputRef.current?.focus();
      inputRef.current?.select();
    }
  }, [isEditing]);

  useEffect(() => {
    if (isActive) rowRef.current?.scrollIntoView?.({ block: 'nearest' });
  }, [isActive]);

  async function handleSaveRename() {
    const trimmed = editTitle.trim();
    if (!trimmed) {
      toast.warn('Title cannot be empty');
      setEditTitle(session.title);
      setIsEditing(false);
      return;
    }
    if (trimmed !== session.title) {
      await patchSession(session.id, { title: trimmed });
    }
    setIsEditing(false);
  }

  function handleCancelRename() {
    setEditTitle(session.title);
    setIsEditing(false);
  }

  function handleRenameKeyDown(e: KeyboardEvent<HTMLInputElement>) {
    if (e.key === 'Enter') {
      e.preventDefault();
      handleSaveRename();
    } else if (e.key === 'Escape') {
      e.preventDefault();
      handleCancelRename();
    }
  }

  async function handleConfirmDelete() {
    setIsDeleting(true);
    await deleteSession(session.id);
    setIsDeleting(false);
    setDeleteConfirmOpen(false);
  }

  const menuItems: MenuItem[] = [
    {
      id: 'rename',
      label: 'Rename',
      icon: Pencil,
      onClick: () => setIsEditing(true),
    },
    {
      id: 'pin',
      label: session.pinned ? 'Unpin' : 'Pin',
      icon: session.pinned ? PinOff : Pin,
      onClick: () => patchSession(session.id, { pinned: !session.pinned }),
    },
    {
      id: 'archive',
      label: session.archived ? 'Unarchive' : 'Archive',
      icon: session.archived ? ArchiveRestore : Archive,
      onClick: () => patchSession(session.id, { archived: !session.archived }),
    },
    {
      id: 'export',
      label: 'Export',
      icon: Download,
      onClick: () => {
        const url = api.exportSessionUrl(session.id);
        window.open(url, '_blank', 'noopener,noreferrer');
      },
    },
    {
      id: 'sep',
      label: '',
      separator: true,
      onClick: () => {},
    },
    {
      id: 'delete',
      label: 'Delete',
      icon: Trash2,
      onClick: () => setDeleteConfirmOpen(true),
    },
  ];

  const clampedPreview = session.preview
    ? session.preview.length > 120
      ? `${session.preview.slice(0, 120)}…`
      : session.preview
    : 'No messages yet';
  const displayTitle =
    session.message_count === 0 &&
    ['new session', 'new chat', 'untitled'].includes(session.title.trim().toLowerCase())
      ? 'New chat'
      : session.title || 'Untitled';

  return (
    <>
      <div
        ref={rowRef}
        onContextMenu={(e) => {
          if (isEditing) return;
          e.preventDefault();
          setMenuOpen(true);
        }}
        onKeyDown={(e) => {
          if (e.key === 'F2' && !isEditing) {
            e.preventDefault();
            setIsEditing(true);
          } else if (e.shiftKey && e.key === 'F10' && !isEditing) {
            e.preventDefault();
            setMenuOpen((prev) => !prev);
          }
        }}
        className={clsx(
          'group relative flex flex-col gap-1 rounded-md transition-colors select-none',
          isActive
            ? 'bg-raised text-ink before:absolute before:left-0 before:top-1.5 before:bottom-1.5 before:w-1 before:bg-accent before:rounded-r-sm'
            : 'text-ink-dim hover:bg-raised/60 hover:text-ink',
        )}
      >
        <div className="relative flex min-w-0 items-start gap-1.5">
          {isEditing ? (
            <input
              ref={inputRef}
              type="text"
              aria-label="Conversation title"
              value={editTitle}
              onChange={(e) => setEditTitle(e.target.value)}
              onKeyDown={handleRenameKeyDown}
              onBlur={handleSaveRename}
              onClick={(e) => e.stopPropagation()}
              className="mx-3 my-2 min-w-0 flex-1 rounded border border-accent bg-panel px-1.5 py-1 text-xs font-medium text-ink focus:outline-none"
            />
          ) : (
            <button
              type="button"
              aria-current={isActive ? 'true' : undefined}
              onClick={onSelect}
              className="flex min-w-0 flex-1 cursor-pointer flex-col gap-1 px-3 py-2 pr-24 text-left"
            >
              <span className="flex min-w-0 items-center gap-1.5">
                {session.pinned && (
                  <Pin size={11} className="shrink-0 text-accent" aria-label="Pinned" />
                )}
                <span
                  title={displayTitle}
                  className="min-w-0 flex-1 truncate text-xs font-medium text-ink"
                >
                  {displayTitle}
                </span>
              </span>
              <span className="truncate text-[11px] leading-tight text-ink-faint">
                {clampedPreview}
              </span>
            </button>
          )}

          <div className="absolute right-1 top-1 flex shrink-0 items-center gap-1">
            <RelativeTime date={session.updated_at} className="text-[10px]" />
            <Menu
              align="right"
              open={menuOpen}
              onOpenChange={setMenuOpen}
              trigger={
                <IconButton
                  label={`Options for ${session.title || 'Untitled'}`}
                  size="sm"
                  className="opacity-0 group-hover:opacity-100 group-focus-within:opacity-100 [@media(hover:none)]:opacity-100 transition-opacity h-6 w-6"
                >
                  <EllipsisVertical size={13} />
                </IconButton>
              }
              items={menuItems}
            />
          </div>
        </div>
      </div>

      <Dialog
        open={deleteConfirmOpen}
        onClose={() => setDeleteConfirmOpen(false)}
        title="Delete Conversation"
        description={`Permanently remove "${session.title || 'Untitled'}"?`}
      >
        <p className="text-xs text-ink-dim mb-4">
          This action cannot be undone. All message history for this thread will be deleted.
        </p>
        <DialogFooter>
          <Button
            variant="ghost"
            size="sm"
            onClick={() => setDeleteConfirmOpen(false)}
            disabled={isDeleting}
          >
            Cancel
          </Button>
          <Button
            variant="danger"
            size="sm"
            loading={isDeleting}
            onClick={handleConfirmDelete}
          >
            Delete
          </Button>
        </DialogFooter>
      </Dialog>
    </>
  );
}

/**
 * Dialog — modal dialog with focus trap and keyboard handling.
 * Props: open, onClose, title (string), description? (string), children, size? ('sm'|'md'|'lg')
 * AGENTS.md R2, R6: Dialog traps focus, closes on Escape, restores focus, uses token backdrop only.
 */
import { type ReactNode, useEffect, useId, useRef } from 'react';
import { createPortal } from 'react-dom';
import { X } from 'lucide-react';
import clsx from 'clsx';
import { IconButton } from './IconButton';

export interface DialogProps {
  open: boolean;
  onClose: () => void;
  title: string;
  description?: string;
  children?: ReactNode;
  size?: 'sm' | 'md' | 'lg';
}

const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

const maxWidthMap: Record<NonNullable<DialogProps['size']>, string> = {
  sm: 'max-w-sm',
  md: 'max-w-md',
  lg: 'max-w-lg',
};

export function Dialog({ open, onClose, title, description, children, size = 'md' }: DialogProps) {
  const titleId = useId();
  const panelRef = useRef<HTMLDivElement>(null);
  const previousFocusRef = useRef<Element | null>(null);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  // Capture focus when opening; restore focus when closing. Only runs on open transitions.
  useEffect(() => {
    if (!open) return;

    previousFocusRef.current = document.activeElement;
    const panel = panelRef.current;
    if (panel) {
      const focusable = Array.from(panel.querySelectorAll<HTMLElement>(FOCUSABLE));
      if (focusable.length > 0 && focusable[0]) {
        focusable[0].focus();
      } else {
        panel.focus();
      }
    }

    return () => {
      if (previousFocusRef.current instanceof HTMLElement) {
        previousFocusRef.current.focus();
      }
      previousFocusRef.current = null;
    };
  }, [open]);

  // Focus trap & Escape handler
  useEffect(() => {
    if (!open) return;

    function handleKeyDown(e: KeyboardEvent) {
      if (e.key === 'Escape') {
        e.stopPropagation();
        onCloseRef.current();
        return;
      }
      if (e.key !== 'Tab' || !panelRef.current) return;

      const focusableEls = Array.from(panelRef.current.querySelectorAll<HTMLElement>(FOCUSABLE));
      if (focusableEls.length === 0) {
        e.preventDefault();
        return;
      }
      const first = focusableEls[0];
      const last = focusableEls[focusableEls.length - 1];
      if (!first || !last) return;

      if (e.shiftKey) {
        if (document.activeElement === first || !panelRef.current.contains(document.activeElement)) {
          e.preventDefault();
          last.focus();
        }
      } else {
        if (document.activeElement === last || !panelRef.current.contains(document.activeElement)) {
          e.preventDefault();
          first.focus();
        }
      }
    }

    document.addEventListener('keydown', handleKeyDown);
    return () => document.removeEventListener('keydown', handleKeyDown);
  }, [open]);

  if (!open) return null;

  return createPortal(
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-canvas/75 backdrop-blur-sm"
      onClick={(e) => {
        if (e.target === e.currentTarget) onCloseRef.current();
      }}
    >
      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={description ? `${titleId}-desc` : undefined}
        className={clsx(
          'bg-overlay border border-line rounded-lg shadow-pop w-full',
          'max-h-[calc(100dvh-2rem)] overflow-y-auto overscroll-contain',
          maxWidthMap[size],
          'transition-transform duration-150 scale-100',
        )}
        onClick={(e) => e.stopPropagation()}
        tabIndex={-1}
      >
        <div className="flex items-center justify-between px-4 pt-4 pb-3 border-b border-line">
          <h2 id={titleId} className="text-sm font-semibold text-ink">
            {title}
          </h2>
          <IconButton label="Close dialog" size="sm" onClick={() => onCloseRef.current()}>
            <X size={14} />
          </IconButton>
        </div>

        {description && (
          <p id={`${titleId}-desc`} className="px-4 pt-3 text-sm text-ink-dim">
            {description}
          </p>
        )}

        <div className="px-4 pb-4 pt-3">{children}</div>
      </div>
    </div>,
    document.body,
  );
}

export function DialogFooter({ children }: { children: ReactNode }) {
  return (
    <div className="flex justify-end gap-2 mt-4 pt-4 border-t border-line">{children}</div>
  );
}

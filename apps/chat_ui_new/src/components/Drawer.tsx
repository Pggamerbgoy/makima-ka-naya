/**
 * Drawer — slide-in side panel from left or right.
 * Props: open, onClose, side ('left'|'right') = 'right', title, children.
 */
import { type ReactNode, useEffect, useRef } from 'react';
import { createPortal } from 'react-dom';
import { X } from 'lucide-react';
import clsx from 'clsx';
import { IconButton } from './IconButton';

export interface DrawerProps {
  open: boolean;
  onClose: () => void;
  side?: 'left' | 'right';
  title: string;
  children?: ReactNode;
}

const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

export function Drawer({ open, onClose, side = 'right', title, children }: DrawerProps) {
  const panelRef = useRef<HTMLDivElement | null>(null);
  const previousFocusRef = useRef<Element | null>(null);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  useEffect(() => {
    if (open) {
      previousFocusRef.current = document.activeElement;
      requestAnimationFrame(() => {
        if (!panelRef.current) return;
        const focusable = panelRef.current.querySelector<HTMLElement>(FOCUSABLE);
        if (focusable) focusable.focus();
      });
    } else {
      if (previousFocusRef.current instanceof HTMLElement) {
        previousFocusRef.current.focus();
      }
      previousFocusRef.current = null;
    }
  }, [open]);

  useEffect(() => {
    if (!open || !panelRef.current) return;

    const panel = panelRef.current;

    function handleKeyDown(e: KeyboardEvent) {
      if (e.key === 'Escape') {
        onCloseRef.current();
        return;
      }
      if (e.key !== 'Tab') return;

      const focusableEls = Array.from(panel.querySelectorAll<HTMLElement>(FOCUSABLE));
      if (focusableEls.length === 0) {
        e.preventDefault();
        return;
      }
      const first = focusableEls[0];
      const last = focusableEls[focusableEls.length - 1];
      if (!first || !last) return;

      if (e.shiftKey) {
        if (document.activeElement === first || !panel.contains(document.activeElement)) {
          e.preventDefault();
          last.focus();
        }
      } else {
        if (document.activeElement === last || !panel.contains(document.activeElement)) {
          e.preventDefault();
          first.focus();
        }
      }
    }

    document.addEventListener('keydown', handleKeyDown);
    return () => document.removeEventListener('keydown', handleKeyDown);
  }, [open]);

  return createPortal(
    <>
      <div
        className={clsx(
          'fixed inset-0 z-40 bg-canvas/75 backdrop-blur-sm transition-opacity duration-[180ms]',
          open ? 'opacity-100 pointer-events-auto' : 'opacity-0 pointer-events-none',
        )}
        onClick={() => onCloseRef.current()}
        aria-hidden="true"
      />

      <div
        ref={(node) => {
          panelRef.current = node;
          if (node) {
            node.inert = !open;
            if (open) node.removeAttribute('inert');
            else node.setAttribute('inert', '');
          }
        }}
        role="dialog"
        aria-modal="true"
        aria-label={title}
        aria-hidden={!open}
        className={clsx(
          'fixed top-0 bottom-0 z-40 w-80 bg-panel shadow-pop flex flex-col',
          'transition-transform duration-[180ms]',
          side === 'left' ? 'left-0' : 'right-0',
          open
            ? 'translate-x-0'
            : side === 'left'
              ? '-translate-x-full'
              : 'translate-x-full',
        )}
        tabIndex={-1}
      >
        <div className="flex items-center justify-between px-4 py-3 border-b border-line shrink-0">
          <h2 className="text-sm font-semibold text-ink">{title}</h2>
          <IconButton label="Close drawer" size="sm" onClick={() => onCloseRef.current()}>
            <X size={14} />
          </IconButton>
        </div>

        <div className="flex-1 overflow-y-auto p-4">{children}</div>
      </div>
    </>,
    document.body,
  );
}

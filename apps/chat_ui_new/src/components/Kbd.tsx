/**
 * Kbd — keyboard shortcut display element.
 *
 * Props:
 *   children — key name(s) to display (e.g. "⌘K", "Enter", "Ctrl")
 */
import { type ReactNode } from 'react';

export interface KbdProps {
  children: ReactNode;
}

export function Kbd({ children }: KbdProps) {
  return (
    <kbd className="inline-flex items-center rounded-sm border border-line-strong bg-raised px-1.5 py-0.5 text-xs font-mono text-ink-dim">
      {children}
    </kbd>
  );
}

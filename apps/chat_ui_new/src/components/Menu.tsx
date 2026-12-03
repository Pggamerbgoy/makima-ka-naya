/**
 * Menu — keyboard-navigable dropdown menu with roving tabindex.
 * Props: trigger (ReactNode), items (MenuItem[]), align ('left'|'right') = 'left', optional controlled open/onOpenChange.
 * Spec: UI_SPEC.md 4.5. Supports Arrow keys, Home/End, Enter/Space, Escape, click-outside.
 */
import {
  type KeyboardEvent,
  type ReactNode,
  useEffect,
  useId,
  useRef,
  useState,
} from 'react';
import clsx from 'clsx';
import type { LucideIcon } from 'lucide-react';

export interface MenuItem {
  id: string;
  label: string;
  icon?: LucideIcon;
  onClick: () => void;
  disabled?: boolean;
  separator?: boolean;
}

export interface MenuProps {
  trigger: ReactNode;
  items: MenuItem[];
  align?: 'left' | 'right';
  className?: string;
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
}

export function Menu({
  trigger,
  items,
  align = 'left',
  className,
  open: controlledOpen,
  onOpenChange,
}: MenuProps) {
  const [internalOpen, setInternalOpen] = useState(false);
  const open = controlledOpen !== undefined ? controlledOpen : internalOpen;

  const [focusedIndex, setFocusedIndex] = useState(-1);
  const containerRef = useRef<HTMLDivElement>(null);
  const itemRefs = useRef<Record<number, HTMLButtonElement | null>>({});
  const menuId = useId();

  const selectableIndices = items
    .map((item, index) => (!item.separator && !item.disabled ? index : -1))
    .filter((idx) => idx !== -1);

  function setMenuOpen(next: boolean) {
    if (controlledOpen === undefined) {
      setInternalOpen(next);
    }
    onOpenChange?.(next);
    if (next) {
      setFocusedIndex(selectableIndices[0] ?? -1);
    } else {
      setFocusedIndex(-1);
    }
  }

  // Close on click outside and handle Escape globally
  useEffect(() => {
    if (!open) return;

    function handleClickOutside(event: MouseEvent) {
      if (containerRef.current && !containerRef.current.contains(event.target as Node)) {
        setMenuOpen(false);
      }
    }

    function handleDocKeyDown(e: globalThis.KeyboardEvent) {
      if (e.key === 'Escape') {
        e.preventDefault();
        setMenuOpen(false);
        containerRef.current?.querySelector<HTMLButtonElement>('button')?.focus();
      }
    }

    document.addEventListener('mousedown', handleClickOutside);
    document.addEventListener('keydown', handleDocKeyDown);
    return () => {
      document.removeEventListener('mousedown', handleClickOutside);
      document.removeEventListener('keydown', handleDocKeyDown);
    };
  });

  // Ensure initial focus when controlled `open` flips true
  useEffect(() => {
    if (open && focusedIndex === -1 && selectableIndices.length > 0) {
      setFocusedIndex(selectableIndices[0] ?? -1);
    }
  }, [open]);

  // Focus exact item button (indexed cleanly in items space, avoiding separator offset mismatch)
  useEffect(() => {
    if (!open || focusedIndex < 0) return;
    itemRefs.current[focusedIndex]?.focus();
  }, [open, focusedIndex]);

  function handleTriggerClick() {
    setMenuOpen(!open);
  }

  function handleKeyDown(e: KeyboardEvent) {
    if (!open) {
      if (e.key === 'ArrowDown' || e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        setMenuOpen(true);
      }
      return;
    }

    if (e.key === 'Escape') {
      e.preventDefault();
      setMenuOpen(false);
      containerRef.current?.querySelector<HTMLButtonElement>('button')?.focus();
      return;
    }

    if (selectableIndices.length === 0) return;

    if (e.key === 'ArrowDown') {
      e.preventDefault();
      const currentPos = selectableIndices.indexOf(focusedIndex);
      const nextPos = (currentPos + 1) % selectableIndices.length;
      setFocusedIndex(selectableIndices[nextPos] ?? -1);
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      const currentPos = selectableIndices.indexOf(focusedIndex);
      const prevPos = (currentPos - 1 + selectableIndices.length) % selectableIndices.length;
      setFocusedIndex(selectableIndices[prevPos] ?? -1);
    } else if (e.key === 'Home') {
      e.preventDefault();
      setFocusedIndex(selectableIndices[0] ?? -1);
    } else if (e.key === 'End') {
      e.preventDefault();
      setFocusedIndex(selectableIndices[selectableIndices.length - 1] ?? -1);
    }
  }

  function handleItemClick(item: MenuItem) {
    if (item.disabled || item.separator) return;
    item.onClick();
    setMenuOpen(false);
  }

  return (
    <div
      ref={containerRef}
      className={clsx('relative inline-flex', className)}
      onKeyDown={handleKeyDown}
    >
      <div
        onClick={handleTriggerClick}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
      >
        {trigger}
      </div>

      {open && (
        <div
          id={menuId}
          role="menu"
          aria-orientation="vertical"
          className={clsx(
            'absolute top-full z-50 mt-1 min-w-[160px] rounded-md bg-overlay shadow-pop border border-line py-1',
            align === 'left' ? 'left-0' : 'right-0',
          )}
        >
          {items.map((item, idx) => {
            if (item.separator) {
              return <div key={item.id} className="border-t border-line my-1" role="separator" />;
            }

            const Icon = item.icon;
            const isFocused = idx === focusedIndex;

            return (
              <button
                key={item.id}
                ref={(el) => {
                  itemRefs.current[idx] = el;
                }}
                role="menuitem"
                type="button"
                tabIndex={isFocused ? 0 : -1}
                disabled={item.disabled}
                onClick={() => handleItemClick(item)}
                className={clsx(
                  'flex items-center gap-2 px-3 py-1.5 text-sm text-left w-full transition-colors cursor-pointer',
                  isFocused && !item.disabled ? 'bg-raised text-ink' : 'text-ink-dim hover:bg-raised hover:text-ink',
                  item.disabled && 'opacity-50 cursor-not-allowed pointer-events-none',
                )}
              >
                {Icon && <Icon size={14} className="shrink-0" />}
                <span className="truncate">{item.label}</span>
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}

/**
 * Tabs — accessible tab bar with keyboard navigation and optional icons.
 *
 * Props:
 *   tabs      — Array<{ id: string; label: string; icon?: ReactNode }>
 *   activeTab — id of the currently active tab
 *   onChange  — callback receiving the id of the newly selected tab
 */
import { type KeyboardEvent, type ReactNode, useRef } from 'react';
import clsx from 'clsx';

export interface TabItem {
  id: string;
  label: string;
  icon?: ReactNode;
}

export interface TabsProps {
  tabs: TabItem[];
  activeTab: string;
  onChange: (id: string) => void;
  ariaLabel?: string;
  className?: string;
}

export function Tabs({ tabs, activeTab, onChange, ariaLabel, className }: TabsProps) {
  const tabRefs = useRef<(HTMLButtonElement | null)[]>([]);

  const handleKeyDown = (e: KeyboardEvent<HTMLButtonElement>, index: number) => {
    let next: number | null = null;

    if (e.key === 'ArrowRight') {
      next = (index + 1) % tabs.length;
    } else if (e.key === 'ArrowLeft') {
      next = (index - 1 + tabs.length) % tabs.length;
    } else if (e.key === 'Home') {
      next = 0;
    } else if (e.key === 'End') {
      next = tabs.length - 1;
    }

    if (next !== null) {
      e.preventDefault();
      tabRefs.current[next]?.focus();
      const nextTab = tabs[next];
      if (nextTab) onChange(nextTab.id);
    }
  };

  return (
    <div
      role="tablist"
      aria-label={ariaLabel}
      className={clsx('flex gap-1 border-b border-line overflow-x-auto', className)}
    >
      {tabs.map((tab, i) => {
        const isActive = tab.id === activeTab;
        return (
          <button
            key={tab.id}
            ref={(el) => {
              tabRefs.current[i] = el;
            }}
            type="button"
            role="tab"
            aria-selected={isActive}
            tabIndex={isActive ? 0 : -1}
            onClick={() => onChange(tab.id)}
            onKeyDown={(e) => handleKeyDown(e, i)}
            className={clsx(
              'inline-flex h-8 shrink-0 items-center gap-2 px-3 text-sm font-medium transition-colors cursor-pointer',
              'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent',
              isActive
                ? 'border-b-2 border-accent text-ink -mb-px'
                : 'text-ink-dim hover:text-ink',
            )}
          >
            {tab.icon}
            <span>{tab.label}</span>
          </button>
        );
      })}
    </div>
  );
}

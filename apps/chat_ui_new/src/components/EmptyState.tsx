/**
 * EmptyState — placeholder when no content or search results exist.
 * Spec: UI_SPEC.md 4.5.
 */
import type { ReactNode } from 'react';
import type { LucideIcon } from 'lucide-react';
import clsx from 'clsx';

export interface EmptyStateProps {
  title: string;
  description?: string;
  icon?: LucideIcon;
  action?: ReactNode;
  className?: string;
}

export function EmptyState({ title, description, icon: Icon, action, className }: EmptyStateProps) {
  return (
    <div
      className={clsx(
        'flex flex-col items-center justify-center gap-2 p-8 text-center',
        className,
      )}
    >
      {Icon && <Icon size={32} className="text-ink-faint mb-1" />}
      <h3 className="text-sm font-medium text-ink">{title}</h3>
      {description && <p className="text-xs text-ink-dim max-w-sm">{description}</p>}
      {action && <div className="mt-3">{action}</div>}
    </div>
  );
}

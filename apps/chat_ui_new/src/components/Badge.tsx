/**
 * Badge — inline status/label chip.
 *
 * Props:
 *   variant  — 'default' | 'ok' | 'warn' | 'danger' | 'info'  (default: 'default')
 *   size     — 'sm' | 'md'  (default: 'sm')
 *   children — badge content
 */
import { type ReactNode } from 'react';
import clsx from 'clsx';

export type BadgeVariant = 'default' | 'ok' | 'warn' | 'danger' | 'info';

export interface BadgeProps {
  variant?: BadgeVariant;
  size?: 'sm' | 'md';
  children: ReactNode;
}

export function Badge({ variant = 'default', size = 'sm', children }: BadgeProps) {
  const variantClasses: Record<NonNullable<BadgeProps['variant']>, string> = {
    default: 'bg-raised text-ink-dim',
    ok: 'bg-ok/10 text-ok',
    warn: 'bg-warn/10 text-warn',
    danger: 'bg-danger/10 text-danger',
    info: 'bg-info/10 text-info',
  };

  const sizeClasses: Record<NonNullable<BadgeProps['size']>, string> = {
    sm: 'px-1.5 py-0.5 text-xs',
    md: 'px-2 py-0.5 text-sm',
  };

  return (
    <span
      className={clsx(
        'inline-flex items-center rounded-sm font-medium',
        variantClasses[variant],
        sizeClasses[size],
      )}
    >
      {children}
    </span>
  );
}

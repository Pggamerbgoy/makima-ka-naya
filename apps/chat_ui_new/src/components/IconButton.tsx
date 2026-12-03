/**
 * IconButton — square icon-only button with accessible label.
 *
 * Props:
 *   label / aria-label — required; used as aria-label and tooltip
 *   size   — 'sm' | 'md'  (default: 'md')
 *   active — pressed/active state  (default: false)
 *   icon   — optional icon node (or use children)
 *   variant — 'primary' | 'secondary' | 'ghost'
 *   ...rest — all standard <button> HTML attributes
 */
import { forwardRef, type ButtonHTMLAttributes } from 'react';
import clsx from 'clsx';

export interface IconButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  label?: string;
  'aria-label'?: string;
  icon?: React.ReactNode;
  size?: 'sm' | 'md';
  active?: boolean;
  variant?: 'primary' | 'secondary' | 'ghost';
}

export const IconButton = forwardRef<HTMLButtonElement, IconButtonProps>(function IconButton(
  {
    label,
    icon,
    size = 'md',
    active = false,
    variant = 'ghost',
    disabled = false,
    className,
    children,
    ...rest
  },
  ref,
) {
  const sizeClasses: Record<NonNullable<IconButtonProps['size']>, string> = {
    sm: 'h-7 w-7',
    md: 'h-8 w-8',
  };

  const accessibleLabel = label || rest['aria-label'] || '';

  return (
    <button
      ref={ref}
      {...rest}
      type={rest.type || 'button'}
      aria-label={accessibleLabel}
      title={accessibleLabel}
      disabled={disabled}
      className={clsx(
        'inline-flex items-center justify-center rounded-md',
        'cursor-pointer transition-colors',
        'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent',
        variant === 'primary'
          ? 'bg-accent text-accent-ink hover:bg-accent/90'
          : variant === 'secondary'
            ? 'bg-raised text-ink border border-line hover:bg-overlay'
            : 'text-ink-dim hover:bg-raised hover:text-ink',
        sizeClasses[size ?? 'md'],
        active && 'bg-raised text-ink',
        disabled && 'opacity-50 cursor-not-allowed',
        className,
      )}
    >
      {icon ?? children}
    </button>
  );
});

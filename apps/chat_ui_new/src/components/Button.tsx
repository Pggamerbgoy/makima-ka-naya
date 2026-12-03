/**
 * Button — primary interactive control.
 *
 * Props:
 *   variant  — visual style: 'primary' | 'secondary' | 'ghost' | 'danger'  (default: 'secondary')
 *   size     — 'sm' | 'md'  (default: 'md')
 *   loading  — show spinner and block interaction  (default: false)
 *   disabled — standard disabled state  (default: false)
 *   ...rest  — all standard <button> HTML attributes
 */
import { forwardRef, type ButtonHTMLAttributes } from 'react';
import { Loader2 } from 'lucide-react';
import clsx from 'clsx';

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: 'primary' | 'secondary' | 'ghost' | 'danger';
  size?: 'sm' | 'md';
  loading?: boolean;
  leftIcon?: React.ReactNode;
  rightIcon?: React.ReactNode;
}

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  {
    variant = 'secondary',
    size = 'md',
    loading = false,
    disabled = false,
    leftIcon,
    rightIcon,
    className,
    children,
    ...rest
  },
  ref,
) {
  const isDisabled = disabled || loading;

  const variantClasses: Record<NonNullable<ButtonProps['variant']>, string> = {
    primary: 'bg-accent text-accent-ink hover:bg-accent/90',
    secondary: 'bg-raised text-ink hover:bg-overlay border border-line',
    ghost: 'text-ink-dim hover:bg-raised hover:text-ink',
    danger: 'bg-danger/10 text-danger hover:bg-danger/20 border border-danger/30',
  };

  const sizeClasses: Record<NonNullable<ButtonProps['size']>, string> = {
    sm: 'h-7 px-2.5 text-xs rounded-sm',
    md: 'h-8 px-3 text-sm rounded-md',
  };

  return (
    <button
      ref={ref}
      {...rest}
      disabled={isDisabled}
      className={clsx(
        'inline-flex items-center gap-1.5 font-medium transition-colors cursor-pointer',
        variantClasses[variant ?? 'secondary'],
        sizeClasses[size ?? 'md'],
        isDisabled && 'opacity-50 cursor-not-allowed',
        className,
      )}
    >
      {loading ? (
        <Loader2
          size={size === 'sm' ? 12 : 14}
          className="animate-spin shrink-0"
        />
      ) : (
        leftIcon
      )}
      {children}
      {rightIcon}
    </button>
  );
});

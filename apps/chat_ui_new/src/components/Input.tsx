/**
 * Input — labeled text input with error and hint support.
 *
 * Props:
 *   label       — optional label rendered above the input
 *   error       — optional error string; shown below, overrides hint
 *   hint        — optional helper text shown below
 *   ...rest     — all standard <input> HTML attributes
 */
import { type InputHTMLAttributes, useId } from 'react';
import clsx from 'clsx';

export interface InputProps extends InputHTMLAttributes<HTMLInputElement> {
  label?: string;
  error?: string;
  hint?: string;
}

export function Input({
  label,
  error,
  hint,
  id: providedId,
  'aria-describedby': describedBy,
  disabled = false,
  className,
  ...rest
}: InputProps) {
  const generatedId = useId();
  const id = providedId || generatedId;
  const descriptionId = error || hint ? `${id}-description` : undefined;
  const ariaDescribedBy = [describedBy, descriptionId].filter(Boolean).join(' ') || undefined;

  return (
    <div className="flex flex-col w-full">
      {label && (
        <label
          htmlFor={id}
          className="text-xs font-medium text-ink-dim mb-1"
        >
          {label}
        </label>
      )}
      <input
        {...rest}
        id={id}
        aria-describedby={ariaDescribedBy}
        aria-invalid={error ? true : rest['aria-invalid']}
        disabled={disabled}
        className={clsx(
          'w-full rounded-md bg-raised border border-line',
          'px-3 py-1.5 text-sm text-ink',
          'placeholder:text-ink-faint',
          'focus:outline-none focus:border-accent focus:ring-1 focus:ring-accent',
          'transition-colors',
          error && 'border-danger focus:border-danger focus:ring-danger',
          disabled && 'opacity-50 cursor-not-allowed',
          className,
        )}
      />
      {error && (
        <p id={descriptionId} role="alert" className="text-xs text-danger mt-1">{error}</p>
      )}
      {!error && hint && (
        <p id={descriptionId} className="text-xs text-ink-faint mt-1">{hint}</p>
      )}
    </div>
  );
}

/**
 * Select — labeled dropdown with error support and custom chevron.
 *
 * Props:
 *   label    — optional label rendered above
 *   error    — optional error string shown below
 *   options  — Array<{ value: string; label: string }>
 *   value    — controlled value
 *   onChange — change handler
 *   disabled — standard disabled state
 *   ...rest  — all other standard <select> HTML attributes
 */
import { type SelectHTMLAttributes, useId } from 'react';
import { ChevronDown } from 'lucide-react';
import clsx from 'clsx';

export interface SelectOption {
  value: string;
  label: string;
}

export interface SelectProps extends SelectHTMLAttributes<HTMLSelectElement> {
  label?: string;
  error?: string;
  options: SelectOption[];
}

export function Select({
  label,
  error,
  options,
  id: providedId,
  'aria-describedby': describedBy,
  disabled = false,
  className,
  ...rest
}: SelectProps) {
  const generatedId = useId();
  const id = providedId || generatedId;
  const descriptionId = error ? `${id}-description` : undefined;
  const ariaDescribedBy = [describedBy, descriptionId].filter(Boolean).join(' ') || undefined;

  return (
    <div className="flex flex-col w-full">
      {label && (
        <label htmlFor={id} className="text-xs font-medium text-ink-dim mb-1">
          {label}
        </label>
      )}
      <div className="relative w-full">
        <select
          {...rest}
          id={id}
          aria-describedby={ariaDescribedBy}
          aria-invalid={error ? true : rest['aria-invalid']}
          disabled={disabled}
          className={clsx(
            'w-full appearance-none rounded-md bg-raised border border-line',
            'pl-3 pr-8 py-1.5 text-sm text-ink',
            'focus:outline-none focus:border-accent',
            'cursor-pointer transition-colors',
            error && 'border-danger focus:border-danger',
            disabled && 'opacity-50 cursor-not-allowed',
            className,
          )}
        >
          {options.map((opt) => (
            <option key={opt.value} value={opt.value}>
              {opt.label}
            </option>
          ))}
        </select>
        <ChevronDown
          size={14}
          className="pointer-events-none absolute right-2 top-1/2 -translate-y-1/2 text-ink-faint"
        />
      </div>
      {error && <p id={descriptionId} role="alert" className="text-xs text-danger mt-1">{error}</p>}
    </div>
  );
}

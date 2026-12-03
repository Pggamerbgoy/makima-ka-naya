/**
 * Switch — accessible toggle button.
 *
 * Props:
 *   checked    — controlled checked state
 *   onChange   — callback receiving new boolean value
 *   label      — optional visible label text
 *   aria-label — accessible label when no visible label is rendered
 *   disabled   — disables interaction
 */
import clsx from 'clsx';

export interface SwitchProps {
  checked: boolean;
  onChange: (checked: boolean) => void;
  label?: string;
  'aria-label'?: string;
  disabled?: boolean;
}

export function Switch({
  checked,
  onChange,
  label,
  'aria-label': ariaLabel,
  disabled = false,
}: SwitchProps) {
  return (
    <label
      className={clsx(
        'inline-flex items-center gap-2',
        disabled ? 'cursor-not-allowed' : 'cursor-pointer',
      )}
    >
      <button
        type="button"
        role="switch"
        aria-checked={checked}
        aria-label={label ? undefined : ariaLabel || 'Toggle setting'}
        disabled={disabled}
        onClick={() => !disabled && onChange(!checked)}
        className={clsx(
          'relative inline-flex shrink-0 w-9 h-5 rounded-full',
          'transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent',
          checked ? 'bg-accent' : 'bg-line-strong',
          disabled && 'opacity-50 cursor-not-allowed',
        )}
      >
        <span
          className={clsx(
            'inline-block w-4 h-4 rounded-full shadow',
            'absolute top-0.5 transition-transform',
            checked ? 'translate-x-4 bg-accent-ink' : 'translate-x-0.5 bg-raised border border-line',
          )}
        />
      </button>
      {label && <span className="text-sm text-ink select-none">{label}</span>}
    </label>
  );
}

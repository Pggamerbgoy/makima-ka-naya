/**
 * Textarea — auto-resizing labeled textarea with error and hint support.
 *
 * Props:
 *   label   — optional label rendered above
 *   error   — optional error string; shown below, overrides hint
 *   hint    — optional helper text shown below
 *   ...rest — all standard <textarea> HTML attributes
 *
 * Ref is forwarded to the underlying <textarea> element.
 */
import {
  type TextareaHTMLAttributes,
  forwardRef,
  useId,
  useCallback,
} from 'react';
import clsx from 'clsx';

export interface TextareaProps extends TextareaHTMLAttributes<HTMLTextAreaElement> {
  label?: string;
  error?: string;
  hint?: string;
}

export const Textarea = forwardRef<HTMLTextAreaElement, TextareaProps>(
  function Textarea(
    { label, error, hint, disabled = false, className, onInput, id: providedId, style, 'aria-describedby': describedBy, ...rest },
    ref,
  ) {
    const generatedId = useId();
    const id = providedId || generatedId;
    const descriptionId = error || hint ? `${id}-description` : undefined;
    const ariaDescribedBy = [describedBy, descriptionId].filter(Boolean).join(' ') || undefined;

    // Auto-resize: reset height then expand to scrollHeight (capped at 240px via CSS max-height)
    const handleInput = useCallback(
      (e: React.FormEvent<HTMLTextAreaElement>) => {
        const el = e.currentTarget;
        el.style.height = 'auto';
        el.style.height = `${el.scrollHeight}px`;
        onInput?.(e);
      },
      [onInput],
    );

    return (
      <div className="flex flex-col w-full">
        {label && (
          <label htmlFor={id} className="text-xs font-medium text-ink-dim mb-1">
            {label}
          </label>
        )}
        <textarea
          {...rest}
          id={id}
          aria-describedby={ariaDescribedBy}
          aria-invalid={error ? true : rest['aria-invalid']}
          ref={ref}
          disabled={disabled}
          rows={1}
          onInput={handleInput}
          className={clsx(
            'w-full rounded-md bg-raised border border-line',
            'px-3 py-1.5 text-sm text-ink',
            'placeholder:text-ink-faint',
            'focus:outline-none focus:border-accent focus:ring-1 focus:ring-accent',
            'transition-colors resize-none overflow-y-auto',
            error && 'border-danger focus:border-danger focus:ring-danger',
            disabled && 'opacity-50 cursor-not-allowed',
            className,
          )}
          style={{ ...style, maxHeight: style?.maxHeight ?? '240px' }}
        />
        {error && <p id={descriptionId} role="alert" className="text-xs text-danger mt-1">{error}</p>}
        {!error && hint && <p id={descriptionId} className="text-xs text-ink-faint mt-1">{hint}</p>}
      </div>
    );
  },
);

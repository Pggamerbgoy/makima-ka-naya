/**
 * Slider — range slider control with optional synchronized numeric input.
 * Spec: UI_SPEC.md 4.5.
 */
import { useId, useState, useEffect } from 'react';
import clsx from 'clsx';

export interface SliderProps {
  value: number;
  onChange: (value: number) => void;
  min: number;
  max: number;
  step?: number;
  label?: string;
  showInput?: boolean;
  disabled?: boolean;
  className?: string;
}

export function Slider({
  value,
  onChange,
  min,
  max,
  step = 1,
  label,
  showInput = true,
  disabled = false,
  className,
}: SliderProps) {
  const id = useId();
  const [inputValue, setInputValue] = useState(String(value));

  useEffect(() => {
    setInputValue(String(value));
  }, [value]);

  function handleRangeChange(e: React.ChangeEvent<HTMLInputElement>) {
    const num = Number(e.target.value);
    onChange(num);
  }

  function handleNumberChange(e: React.ChangeEvent<HTMLInputElement>) {
    setInputValue(e.target.value);
    const num = Number(e.target.value);
    if (!isNaN(num) && num >= min && num <= max) {
      onChange(num);
    }
  }

  function handleNumberBlur() {
    const parsed = Number(inputValue);
    const clamped = Number.isFinite(parsed) ? Math.min(max, Math.max(min, parsed)) : min;
    const snapped = min + Math.round((clamped - min) / step) * step;
    const decimals = Math.min(8, Math.max(
      String(min).split('.')[1]?.length ?? 0,
      String(step).split('.')[1]?.length ?? 0,
    ));
    const normalized = Number(Math.min(max, Math.max(min, snapped)).toFixed(decimals));
    onChange(normalized);
    setInputValue(String(normalized));
  }

  return (
    <div className={clsx('flex flex-col gap-1.5', className)}>
      {label && (
        <label htmlFor={id} className="text-xs font-medium text-ink-dim">
          {label}
        </label>
      )}
      <div className="flex items-center gap-3">
        <input
          id={id}
          type="range"
          min={min}
          max={max}
          step={step}
          value={value}
          disabled={disabled}
          onChange={handleRangeChange}
          className={clsx(
            'flex-1 h-1.5 rounded-full bg-line cursor-pointer accent-accent',
            disabled && 'opacity-50 cursor-not-allowed',
          )}
        />
        {showInput && (
          <input
            type="number"
            min={min}
            max={max}
            step={step}
            value={inputValue}
            disabled={disabled}
            onChange={handleNumberChange}
            onBlur={handleNumberBlur}
            aria-label={label ? `${label} numeric value` : 'Numeric value'}
            className={clsx(
              'w-16 rounded-md bg-raised border border-line px-2 py-1 text-xs text-ink text-right font-mono',
              'focus:outline-none focus:border-accent focus:ring-1 focus:ring-accent',
              disabled && 'opacity-50 cursor-not-allowed',
            )}
          />
        )}
      </div>
    </div>
  );
}

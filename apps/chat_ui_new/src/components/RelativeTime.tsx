/**
 * RelativeTime — formatted relative time element that updates every minute.
 * Safely guards against invalid/NaN timestamps so malformed values never throw RangeError.
 * Spec: UI_SPEC.md 4.5, R3.
 */
import { useEffect, useState } from 'react';
import clsx from 'clsx';
import { formatRelativeTime, secondsToDate } from '../lib/time';

export interface RelativeTimeProps {
  date: Date | number;
  className?: string;
}

export function RelativeTime({ date, className }: RelativeTimeProps) {
  const ms = typeof date === 'number' ? date * 1000 : date instanceof Date ? date.getTime() : NaN;
  const isValid = Number.isFinite(ms);

  const [text, setText] = useState(() =>
    isValid ? formatRelativeTime(typeof date === 'number' ? secondsToDate(date) : new Date(ms)) : '—',
  );

  useEffect(() => {
    if (!isValid) {
      setText('—');
      return;
    }

    const targetDate = new Date(ms);
    setText(formatRelativeTime(targetDate));

    const interval = setInterval(() => {
      setText(formatRelativeTime(targetDate));
    }, 60_000);

    return () => clearInterval(interval);
  }, [ms, isValid]);

  if (!isValid) {
    return <span className={clsx('text-xs text-ink-faint', className)}>—</span>;
  }

  const d = new Date(ms);

  return (
    <time
      dateTime={d.toISOString()}
      title={d.toLocaleString()}
      className={clsx('text-xs text-ink-faint', className)}
    >
      {text}
    </time>
  );
}

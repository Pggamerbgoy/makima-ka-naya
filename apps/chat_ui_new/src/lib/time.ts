/**
 * Time utilities. Spec: UI_SPEC.md 4.5, 7.
 * Session/message created_at / updated_at are epoch SECONDS — multiply by 1000 for Date.
 * Step timestamps and latencies are milliseconds.
 */

/** Convert epoch seconds (server format) to a Date object. */
export const secondsToDate = (s: number): Date => new Date(s * 1000);

const MINUTE = 60_000;
const HOUR = 3_600_000;
const DAY = 86_400_000;

/** Human-readable relative time string (e.g. "just now", "5 min ago", "3 hr ago", "2 days ago"). */
export function formatRelativeTime(date: Date, now = new Date()): string {
  const diff = now.getTime() - date.getTime();
  if (diff < MINUTE) return 'just now';
  if (diff < HOUR) return `${Math.floor(diff / MINUTE)} min ago`;
  if (diff < DAY) return `${Math.floor(diff / HOUR)} hr ago`;
  if (diff < 7 * DAY) return `${Math.floor(diff / DAY)} days ago`;
  return date.toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
}

export type DayGroup = 'pinned' | 'today' | 'yesterday' | 'week' | 'older';

/** Classify a date into a day group for thread list grouping. */
export function getDayGroup(date: Date, now = new Date()): DayGroup {
  const start = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const d = date.getTime();
  if (d >= start) return 'today';
  if (d >= start - DAY) return 'yesterday';
  if (d >= start - 6 * DAY) return 'week';
  return 'older';
}

/** Format milliseconds into a human-readable duration string. */
export function formatDurationMs(ms: number): string {
  if (ms < 1000) return `${Math.round(ms)} ms`;
  return `${(ms / 1000).toFixed(1)} s`;
}

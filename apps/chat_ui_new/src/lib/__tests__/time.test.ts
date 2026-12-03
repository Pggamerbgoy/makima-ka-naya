import { describe, it, expect } from 'vitest';
import { secondsToDate, formatRelativeTime, getDayGroup, formatDurationMs } from '../time';

describe('secondsToDate', () => {
  it('converts epoch seconds to Date', () => {
    const d = secondsToDate(1_700_000_000);
    expect(d.getFullYear()).toBeGreaterThanOrEqual(2023);
    expect(d.getTime()).toBe(1_700_000_000 * 1000);
  });

  it('never returns 1970 for a modern timestamp', () => {
    // 1.7e9 seconds ≈ 2023
    const d = secondsToDate(1.7e9);
    expect(d.getFullYear()).toBeGreaterThan(2000);
  });
});

describe('formatRelativeTime', () => {
  const now = new Date('2024-01-15T12:00:00Z');

  it('shows "just now" for < 1 minute', () => {
    expect(formatRelativeTime(new Date('2024-01-15T11:59:30Z'), now)).toBe('just now');
  });

  it('shows minutes', () => {
    expect(formatRelativeTime(new Date('2024-01-15T11:55:00Z'), now)).toBe('5 min ago');
  });

  it('shows hours', () => {
    expect(formatRelativeTime(new Date('2024-01-15T09:00:00Z'), now)).toBe('3 hr ago');
  });

  it('shows days', () => {
    expect(formatRelativeTime(new Date('2024-01-13T12:00:00Z'), now)).toBe('2 days ago');
  });
});

describe('getDayGroup', () => {
  it('classifies today', () => {
    const now = new Date();
    const today = new Date(now.getFullYear(), now.getMonth(), now.getDate(), 10);
    expect(getDayGroup(today, now)).toBe('today');
  });

  it('classifies yesterday', () => {
    const now = new Date('2024-01-15T12:00:00Z');
    expect(getDayGroup(new Date('2024-01-14T10:00:00Z'), now)).toBe('yesterday');
  });

  it('classifies this week', () => {
    const now = new Date('2024-01-15T12:00:00Z');
    expect(getDayGroup(new Date('2024-01-10T10:00:00Z'), now)).toBe('week');
  });

  it('classifies older', () => {
    const now = new Date('2024-01-15T12:00:00Z');
    expect(getDayGroup(new Date('2024-01-01T10:00:00Z'), now)).toBe('older');
  });
});

describe('formatDurationMs', () => {
  it('formats milliseconds', () => {
    expect(formatDurationMs(820)).toBe('820 ms');
  });
  it('formats seconds', () => {
    expect(formatDurationMs(3200)).toBe('3.2 s');
  });
});

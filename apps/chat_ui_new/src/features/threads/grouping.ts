/**
 * Pure helper for organizing session summaries into timeline groups.
 * Spec: UI_SPEC.md 5.1.
 * Groups: Pinned / Today / Yesterday / Previous 7 days / Older / Archived.
 */
import type { SessionSummary } from '../../protocol/types';
import { getDayGroup, secondsToDate } from '../../lib/time';

export type GroupKey = 'pinned' | 'today' | 'yesterday' | 'week' | 'older' | 'archived';

export interface ThreadGroup {
  key: GroupKey;
  label: string;
  sessions: SessionSummary[];
}

export const GROUP_LABELS: Record<GroupKey, string> = {
  pinned: 'Pinned',
  today: 'Today',
  yesterday: 'Yesterday',
  week: 'Previous 7 days',
  older: 'Older',
  archived: 'Archived',
};

export function groupSessions(sessions: SessionSummary[], now = new Date()): ThreadGroup[] {
  const buckets: Record<GroupKey, SessionSummary[]> = {
    pinned: [],
    today: [],
    yesterday: [],
    week: [],
    older: [],
    archived: [],
  };

  for (const session of sessions) {
    if (session.archived) {
      buckets.archived.push(session);
      continue;
    }
    if (session.pinned) {
      buckets.pinned.push(session);
      continue;
    }

    // Timestamps are epoch seconds
    const date = secondsToDate(session.updated_at || session.created_at);
    const dayGroup = getDayGroup(date, now);
    buckets[dayGroup].push(session);
  }

  // Sort each bucket by updated_at descending
  for (const key of Object.keys(buckets) as GroupKey[]) {
    buckets[key].sort((a, b) => b.updated_at - a.updated_at);
  }

  const order: GroupKey[] = ['pinned', 'today', 'yesterday', 'week', 'older', 'archived'];

  return order
    .map((key) => ({
      key,
      label: GROUP_LABELS[key],
      sessions: buckets[key],
    }))
    .filter((group) => group.sessions.length > 0);
}

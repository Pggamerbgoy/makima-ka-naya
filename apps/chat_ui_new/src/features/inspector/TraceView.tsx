/**
 * TraceView — execution timeline inspector for the selected message or live task.
 * Spec: UI_SPEC.md 5.3.
 * Header summary, StepRow list, fallback for tool_trace, and 150-step pagination threshold.
 */
import { useEffect, useMemo, useState } from 'react';
import { Activity, AlertTriangle, CheckCircle2, ChevronLeft, ChevronRight, Clock, HelpCircle } from 'lucide-react';
import type { ExecutionStep } from '../../protocol/types';
import { formatDurationMs } from '../../lib/time';
import { useRuns } from '../../state/runs';
import { useUi } from '../../state/ui';
import { StepRow } from './StepRow';
import { Button } from '../../components/Button';
import { EmptyState } from '../../components/EmptyState';

const PAGE_SIZE = 50;
const PAGINATION_THRESHOLD = 150;

export function TraceView() {
  const selectedMessage = useUi((s) => s.selectedMessage);
  const activeSessionId = useUi((s) => s.activeSessionId);
  const activeTaskId = useRuns((s) => s.activeTaskId);
  const runs = useRuns((s) => s.runs);
  const activeRun = activeTaskId ? runs[activeTaskId] ?? null : null;
  const selectedRun = useMemo(() => {
    if (!selectedMessage || !activeSessionId) return null;
    return (
      Object.values(runs).find(
        (run) =>
          run.sessionId === activeSessionId &&
          run.finalMessage?.message_id === selectedMessage.id,
      ) ?? null
    );
  }, [activeSessionId, runs, selectedMessage]);
  const relevantRun = selectedMessage ? selectedRun : activeRun;

  const [page, setPage] = useState(0);

  useEffect(() => {
    setPage(0);
  }, [selectedMessage?.id, relevantRun?.taskId]);

  // Derive steps from live run, message.metadata.steps, or message.metadata.tool_trace fallback
  const rawSteps: ExecutionStep[] = useMemo(() => {
    // Prefer the run belonging to the selected message; otherwise show the live run.
    if (relevantRun && relevantRun.steps.length > 0) {
      return relevantRun.steps;
    }

    if (!selectedMessage) return [];

    if (selectedMessage.metadata?.steps && selectedMessage.metadata.steps.length > 0) {
      return selectedMessage.metadata.steps;
    }

    // Fallback: convert tool_trace strings to step models
    if (selectedMessage.metadata?.tool_trace && selectedMessage.metadata.tool_trace.length > 0) {
      return selectedMessage.metadata.tool_trace.map((traceStr, index) => ({
        id: `trace-${index}`,
        type: 'tool' as const,
        name: traceStr,
        status: 'completed' as const,
      }));
    }

    return [];
  }, [selectedMessage, relevantRun]);

  // Header summary statistics
  const { totalTimeMs, failedCount, runningCount, approvalCount, completedCount } = useMemo(() => {
    let time = 0;
    let failed = 0;
    let running = 0;
    let awaitingApproval = 0;
    let completed = 0;

    for (const step of rawSteps) {
      if (step.durationMs) time += step.durationMs;
      if (step.status === 'failed') failed += 1;
      if (step.status === 'running') running += 1;
      if (step.status === 'awaiting_approval') awaitingApproval += 1;
      if (step.status === 'completed') completed += 1;
    }

    return {
      totalTimeMs: time,
      failedCount: failed,
      runningCount: running,
      approvalCount: awaitingApproval,
      completedCount: completed,
    };
  }, [rawSteps]);

  // Acceptance Criterion 7: Empty trace state text
  if (rawSteps.length === 0) {
    return (
      <EmptyState
        title={selectedMessage ? 'No execution trace recorded' : 'Select a message to see how it was made'}
        description={
          selectedMessage
            ? 'This message has no recorded steps or tool activity.'
            : 'Inspect tool invocations, reasoning thoughts, and execution latencies.'
        }
        icon={HelpCircle}
        className="h-full justify-center"
      />
    );
  }

  // Acceptance Criterion 8: Paginate/window once steps exceed 150
  const isLargeList = rawSteps.length > PAGINATION_THRESHOLD;
  const totalPages = isLargeList ? Math.ceil(rawSteps.length / PAGE_SIZE) : 1;
  const displaySteps = isLargeList
    ? rawSteps.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE)
    : rawSteps;

  return (
    <div className="flex flex-col h-full bg-panel text-ink text-xs">
      {/* Summary Header */}
      <div className="p-3 border-b border-line bg-raised/30 flex items-center justify-between gap-2 shrink-0">
        <div className="flex items-center gap-3">
          <div className="flex items-center gap-1.5 font-medium text-ink">
            <Activity size={14} className="text-accent" />
            <span>{rawSteps.length} Steps</span>
          </div>

          {totalTimeMs > 0 && (
            <div className="flex items-center gap-1 text-ink-dim">
              <Clock size={12} />
              <span>{formatDurationMs(totalTimeMs)}</span>
            </div>
          )}
        </div>

        <div className="flex items-center gap-2">
          {failedCount > 0 ? (
            <span className="flex items-center gap-1 text-danger font-medium">
              <AlertTriangle size={12} />
              {failedCount} Failed
            </span>
          ) : approvalCount > 0 ? (
            <span className="flex items-center gap-1 text-warn font-medium" role="status">
              <HelpCircle size={12} />
              Awaiting approval
            </span>
          ) : runningCount > 0 ? (
            <span className="flex items-center gap-1 text-accent font-medium" role="status">
              <Activity size={12} className="animate-pulse" />
              In progress
            </span>
          ) : completedCount === rawSteps.length ? (
            <span className="flex items-center gap-1 text-ok font-medium">
              <CheckCircle2 size={12} />
              Clean Run
            </span>
          ) : (
            <span className="flex items-center gap-1 text-ink-dim font-medium">
              <HelpCircle size={12} />
              Status unavailable
            </span>
          )}
        </div>
      </div>

      {/* Steps List */}
      <div className="flex-1 overflow-y-auto p-3 space-y-2">
        {displaySteps.map((step, idx) => (
          <StepRow
            key={step.id || idx}
            step={step}
            index={isLargeList ? page * PAGE_SIZE + idx : idx}
          />
        ))}
      </div>

      {/* Pagination controls for >150 steps */}
      {isLargeList && (
        <div className="p-2 border-t border-line bg-raised/40 flex items-center justify-between shrink-0">
          <span className="text-[11px] text-ink-dim">
            Page {page + 1} of {totalPages} ({rawSteps.length} total steps)
          </span>
          <div className="flex items-center gap-1">
            <Button
              variant="ghost"
              size="sm"
              disabled={page === 0}
              onClick={() => setPage((p) => Math.max(0, p - 1))}
              className="h-6 px-2 text-xs"
            >
              <ChevronLeft size={12} />
            </Button>
            <Button
              variant="ghost"
              size="sm"
              disabled={page >= totalPages - 1}
              onClick={() => setPage((p) => Math.min(totalPages - 1, p + 1))}
              className="h-6 px-2 text-xs"
            >
              <ChevronRight size={12} />
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}

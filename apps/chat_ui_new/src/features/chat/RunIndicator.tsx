/**
 * RunIndicator — live assistant placeholder during active task execution.
 * Spec: UI_SPEC.md 5.2, 6.4.
 * Passes permission_id key to ApprovalCard so consecutive approvals reset timer & decision state.
 */
import { useEffect, useState } from 'react';
import { Loader2, RefreshCw, Square, Wrench } from 'lucide-react';
import type { RunState } from '../../state/runs';
import { connection } from '../../state/connection';
import { Button } from '../../components/Button';
import { Badge } from '../../components/Badge';
import { toast } from '../../components/toast';
import { ApprovalCard } from './ApprovalCard';

export interface RunIndicatorProps {
  run: RunState;
  onRefresh?: () => void;
}

const STAGE_LABELS: Record<string, string> = {
  planning: 'Planning',
  dispatching_tools: 'Using tools',
  generating_response: 'Writing the answer',
  completed: 'Completed',
  cancelled: 'Cancelled',
  error: 'Error',
};

export function RunIndicator({ run, onRefresh }: RunIndicatorProps) {
  const [elapsedSeconds, setElapsedSeconds] = useState(0);

  useEffect(() => {
    const start = Date.now();
    setElapsedSeconds(0);
    const interval = setInterval(() => {
      setElapsedSeconds(Math.floor((Date.now() - start) / 1000));
    }, 1000);

    return () => clearInterval(interval);
  }, [run.taskId]);

  function handleCancel() {
    const accepted = connection.sendFrame({
      type: 'cancel_task',
      task_id: run.taskId,
    });
    if (!accepted) toast.warn('Reconnect before cancelling this task.');
  }

  const stageDisplay = run.reconnectedUnknown
    ? 'Reconnected — task state unknown'
    : run.statusStage
      ? STAGE_LABELS[run.statusStage] || run.statusStage
      : 'Processing request';

  return (
    <div className="flex flex-col gap-2 p-3.5 rounded-lg border border-line bg-raised/50 my-2 max-w-[var(--measure)]">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Loader2 size={15} className="animate-spin text-accent" />
          <span className="text-xs font-medium text-ink">{stageDisplay}</span>
          {run.tool && (
            <Badge variant="info" size="sm">
              <span className="flex items-center gap-1 font-mono text-[10px]">
                <Wrench size={10} />
                {run.tool}
              </span>
            </Badge>
          )}
        </div>

        <div className="flex items-center gap-2">
          <span className="text-[11px] font-mono text-ink-faint">{elapsedSeconds}s</span>
          {run.reconnectedUnknown && onRefresh && (
            <Button variant="secondary" size="sm" onClick={onRefresh} className="h-6 px-2 text-[11px]">
              <RefreshCw size={10} />
              <span>Refresh</span>
            </Button>
          )}
          <Button
            variant="ghost"
            size="sm"
            onClick={handleCancel}
            className="h-6 px-2 text-[11px] text-danger hover:bg-danger/10"
          >
            <Square size={10} className="fill-current" />
            <span>Cancel</span>
          </Button>
        </div>
      </div>

      {run.delta && (
        <div className="text-xs text-ink-dim whitespace-pre-wrap font-mono bg-panel/50 p-2 rounded border border-line/40">
          {run.delta}
        </div>
      )}

      {run.permissionRequest && (
        <ApprovalCard key={run.permissionRequest.permission_id} request={run.permissionRequest} />
      )}
    </div>
  );
}

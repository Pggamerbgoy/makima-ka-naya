/**
 * StepRow — individual execution step row in the trace timeline.
 * Spec: UI_SPEC.md 5.3.
 * Supports persisted thought steps stored in `stage`, keyboard-accessible disclosure button,
 * and copyable error alert.
 */
import { useState } from 'react';
import {
  AlertCircle,
  Brain,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Clock,
  Copy,
  Loader2,
  Wrench,
  XCircle,
} from 'lucide-react';
import clsx from 'clsx';
import type { ExecutionStep, StepStatus } from '../../protocol/types';
import { copyToClipboard } from '../../lib/clipboard';
import { formatDurationMs } from '../../lib/time';
import { Badge, type BadgeVariant } from '../../components/Badge';
import { IconButton } from '../../components/IconButton';
import { JsonViewer } from '../../components/JsonViewer';

export interface StepRowProps {
  step: ExecutionStep;
  index: number;
}

const statusBadgeVariants: Record<StepStatus, BadgeVariant> = {
  running: 'info',
  completed: 'ok',
  failed: 'danger',
  awaiting_approval: 'warn',
};

function TypeIcon({ type }: { type: ExecutionStep['type'] }) {
  switch (type) {
    case 'thought':
      return <Brain size={14} className="text-accent shrink-0" />;
    case 'tool':
      return <Wrench size={14} className="text-info shrink-0" />;
    case 'status':
      return <Clock size={14} className="text-ink-dim shrink-0" />;
  }
}

function StatusIndicator({ status }: { status: StepStatus }) {
  switch (status) {
    case 'running':
      return <Loader2 size={13} className="animate-spin text-accent shrink-0" />;
    case 'completed':
      return <CheckCircle2 size={13} className="text-ok shrink-0" />;
    case 'failed':
      return <XCircle size={13} className="text-danger shrink-0" />;
    case 'awaiting_approval':
      return <AlertCircle size={13} className="text-warn shrink-0" />;
  }
}

export function StepRow({ step, index }: StepRowProps) {
  const [expanded, setExpanded] = useState(false);
  const [copiedError, setCopiedError] = useState(false);

  const detailArguments =
    step.arguments ?? (step.type === 'thought' && step.stage ? step.stage : undefined);
  const title =
    step.name ||
    (step.type === 'thought' ? 'Reasoning Thought' : step.stage) ||
    `Step ${index + 1}`;

  const hasDetails = Boolean(detailArguments || step.result !== undefined || step.error);

  async function handleCopyError() {
    if (!step.error) return;
    if (await copyToClipboard(step.error)) {
      setCopiedError(true);
      setTimeout(() => setCopiedError(false), 1500);
    }
  }

  const headerInner = (
    <>
      <div className="flex items-center gap-2 min-w-0 flex-1">
        {hasDetails ? (
          expanded ? (
            <ChevronDown size={13} className="text-ink-faint shrink-0" />
          ) : (
            <ChevronRight size={13} className="text-ink-faint shrink-0" />
          )
        ) : (
          <div className="w-3.5" />
        )}

        <TypeIcon type={step.type} />
        <span className="truncate text-xs font-medium text-ink">{title}</span>
        <Badge variant={statusBadgeVariants[step.status]} size="sm">
          <span className="capitalize">{step.status.replace('_', ' ')}</span>
        </Badge>
      </div>

      <div className="flex items-center gap-2 shrink-0">
        {step.durationMs !== undefined && (
          <span className="text-[10px] font-mono text-ink-faint">
            {formatDurationMs(step.durationMs)}
          </span>
        )}
        <StatusIndicator status={step.status} />
      </div>
    </>
  );

  return (
    <div
      className={clsx(
        'rounded-md border border-line bg-raised/40 transition-colors',
        step.status === 'running' && 'animate-pulse border-accent/40',
        step.status === 'failed' && 'border-danger/40 bg-danger/5',
      )}
    >
      {hasDetails ? (
        <button
          type="button"
          aria-expanded={expanded}
          onClick={() => setExpanded((p) => !p)}
          className="flex w-full items-center justify-between gap-2 p-2.5 text-left select-none cursor-pointer hover:bg-raised/80 rounded-md"
        >
          {headerInner}
        </button>
      ) : (
        <div className="flex items-center justify-between gap-2 p-2.5 select-none">
          {headerInner}
        </div>
      )}

      {expanded && hasDetails && (
        <div className="p-3 border-t border-line/50 space-y-2.5 bg-panel/30 text-xs">
          {step.error && (
            <div
              role="alert"
              className="flex items-start gap-2 p-2 rounded bg-danger/10 border border-danger/30 text-danger text-xs"
            >
              <XCircle size={14} className="shrink-0 mt-0.5" />
              <div className="flex-1 min-w-0">
                <span className="font-semibold block text-[11px] uppercase tracking-wider">
                  Error Details
                </span>
                <p className="font-mono text-[11px] break-words">{step.error}</p>
              </div>
              <IconButton
                label="Copy error details"
                size="sm"
                onClick={handleCopyError}
                className="h-6 w-6 text-danger"
              >
                {copiedError ? <Check size={12} className="text-ok" /> : <Copy size={12} />}
              </IconButton>
            </div>
          )}

          {detailArguments && (
            <div>
              <span className="text-[10px] uppercase font-semibold tracking-wider text-ink-faint block mb-1">
                {step.type === 'thought' ? 'Thought Content' : 'Arguments'}
              </span>
              <JsonViewer data={detailArguments} initialExpanded={true} />
            </div>
          )}

          {step.result !== undefined && (
            <div>
              <span className="text-[10px] uppercase font-semibold tracking-wider text-ink-faint block mb-1">
                Result Output
              </span>
              <JsonViewer data={step.result} initialExpanded={false} />
            </div>
          )}
        </div>
      )}
    </div>
  );
}

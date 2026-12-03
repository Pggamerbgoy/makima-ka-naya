/**
 * ApprovalCard — inline authorization card for permission_request events.
 * Spec: UI_SPEC.md 5.2.
 * role="alertdialog", risk badge, pure 120s countdown (never negative),
 * initial focus on Deny for high risk, single-response lock, connection-lost state.
 */
import { useEffect, useId, useRef, useState } from 'react';
import { AlertTriangle, Check, Clock, ShieldAlert, X } from 'lucide-react';
import clsx from 'clsx';
import type { ServerEvent } from '../../protocol/events';
import { connection } from '../../state/connection';
import { useUi } from '../../state/ui';
import { Badge, type BadgeVariant } from '../../components/Badge';
import { Button } from '../../components/Button';
import { JsonViewer } from '../../components/JsonViewer';

export type PermissionRequestEvent = Extract<ServerEvent, { type: 'permission_request' }>;

export interface ApprovalCardProps {
  request: PermissionRequestEvent;
  receivedAt?: number;
  onAnswered?: (allowed: boolean) => void;
}

/** Pure function calculating remaining seconds; guaranteed never negative */
export function calculateRemainingSeconds(
  receivedAtMs: number,
  nowMs: number,
  totalSeconds = 120,
): number {
  const elapsed = Math.floor((nowMs - receivedAtMs) / 1000);
  return Math.max(0, totalSeconds - elapsed);
}

export function getRiskBadgeVariant(riskLevel?: string): BadgeVariant {
  switch (riskLevel?.toLowerCase()) {
    case 'low':
      return 'info';
    case 'medium':
      return 'warn';
    case 'high':
      return 'danger';
    default:
      return 'warn';
  }
}

export function ApprovalCard({
  request,
  receivedAt = Date.now(),
  onAnswered,
}: ApprovalCardProps) {
  const [receivedTimestamp] = useState(receivedAt);
  const [remaining, setRemaining] = useState(() =>
    calculateRemainingSeconds(receivedTimestamp, Date.now()),
  );
  const [answered, setAnswered] = useState<'allowed' | 'denied' | null>(null);

  const titleId = useId();
  const descId = useId();
  const denyButtonRef = useRef<HTMLButtonElement>(null);
  const hasRespondedRef = useRef(false);
  const connectionState = useUi((s) => s.connection);

  const isHighRisk = request.risk_level?.toLowerCase() === 'high';
  const isExpired = remaining <= 0;
  const isDisconnected = connectionState === 'offline' && !answered;

  // Initial focus on Deny for high risk per Acceptance Criterion 2
  useEffect(() => {
    if (isHighRisk && !answered && denyButtonRef.current) {
      denyButtonRef.current.focus();
    }
  }, [isHighRisk, answered]);

  // Countdown timer
  useEffect(() => {
    if (answered || isExpired) return;

    const interval = setInterval(() => {
      const rem = calculateRemainingSeconds(receivedTimestamp, Date.now());
      setRemaining(rem);
      if (rem <= 0) {
        clearInterval(interval);
      }
    }, 1000);

    return () => clearInterval(interval);
  }, [receivedTimestamp, answered, isExpired]);

  function handleDecision(allowed: boolean) {
    if (hasRespondedRef.current || isExpired || isDisconnected) return;
    hasRespondedRef.current = true;

    setAnswered(allowed ? 'allowed' : 'denied');

    connection.sendFrame({
      type: 'permission_response',
      permission_id: request.permission_id,
      allowed,
    });

    onAnswered?.(allowed);
  }

  const progressPct = Math.max(0, Math.min(100, (remaining / 120) * 100));

  return (
    <div
      role="alertdialog"
      aria-labelledby={titleId}
      aria-describedby={descId}
      className={clsx(
        'rounded-lg border bg-overlay p-4 shadow-pop my-3 max-w-[var(--measure)] w-full transition-all',
        isHighRisk ? 'border-danger/40' : 'border-warn/40',
      )}
    >
      {/* Header */}
      <div className="flex items-center justify-between gap-2 mb-2">
        <div className="flex items-center gap-2">
          {isHighRisk ? (
            <ShieldAlert size={16} className="text-danger shrink-0" />
          ) : (
            <AlertTriangle size={16} className="text-warn shrink-0" />
          )}
          <span id={titleId} className="text-xs font-semibold text-ink">Permission Required</span>
          <Badge variant={getRiskBadgeVariant(request.risk_level)} size="sm">
            {(request.risk_level || 'UNKNOWN').toUpperCase()} RISK
          </Badge>
        </div>

        {/* Countdown display */}
        {!answered && !isDisconnected && (
          <div className="flex items-center gap-1 text-[11px] font-mono text-ink-dim">
            <Clock size={11} />
            <span>{isExpired ? 'Expired' : `${remaining}s`}</span>
          </div>
        )}
      </div>

      {/* Progress bar */}
      {!answered && !isDisconnected && (
        <div className="w-full h-1 bg-line rounded-full overflow-hidden mb-3">
          <div
            className={clsx(
              'h-full transition-all duration-1000',
              remaining < 20 ? 'bg-danger' : 'bg-accent',
            )}
            style={{ width: `${progressPct}%` }}
          />
        </div>
      )}

      {/* Tool & Reason description */}
      <div id={descId} className="space-y-1 mb-3 text-xs">
        <div className="text-ink">
          Agent requests permission to execute <code className="font-mono text-accent font-semibold">{request.tool}</code>.
        </div>
        {request.reason && (
          <p className="text-ink-dim text-[11px] leading-relaxed italic bg-raised/40 p-2 rounded border border-line/50">
            &ldquo;{request.reason}&rdquo;
          </p>
        )}
      </div>

      {/* Arguments viewer */}
      <div className="mb-4">
        <span className="text-[11px] font-medium text-ink-dim block mb-1">Arguments:</span>
        <JsonViewer data={request.arguments} initialExpanded={false} />
      </div>

      {/* Status banner or Action buttons */}
      {answered && (
        <div
          role="status"
          className={clsx(
            'flex items-center gap-2 p-2 rounded text-xs font-medium',
            answered === 'allowed' ? 'bg-ok/10 text-ok border border-ok/30' : 'bg-danger/10 text-danger border border-danger/30',
          )}
        >
          {answered === 'allowed' ? <Check size={14} /> : <X size={14} />}
          <span>Decision recorded: {answered === 'allowed' ? 'Allowed' : 'Denied'}</span>
        </div>
      )}

      {!answered && isExpired && (
        <div role="status" className="p-2 rounded bg-raised text-xs text-ink-faint border border-line">
          Expired (auto-denied by server after 120s timeout).
        </div>
      )}

      {!answered && isDisconnected && (
        <div role="status" className="p-2 rounded bg-danger/10 text-danger text-xs border border-danger/20">
          Connection lost, auto-denied by server.
        </div>
      )}

      {!answered && !isExpired && !isDisconnected && (
        <div className="flex items-center justify-end gap-2.5 pt-2 border-t border-line/40">
          <Button
            ref={denyButtonRef}
            variant="danger"
            size="sm"
            onClick={() => handleDecision(false)}
          >
            <X size={13} />
            <span>Deny</span>
          </Button>
          <Button
            variant="primary"
            size="sm"
            onClick={() => handleDecision(true)}
          >
            <Check size={13} />
            <span>Allow</span>
          </Button>
        </div>
      )}
    </div>
  );
}

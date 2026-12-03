/**
 * ErrorState — error display with optional retry action.
 * Spec: UI_SPEC.md 4.5. role="alert".
 */
import { XCircle } from 'lucide-react';
import clsx from 'clsx';
import { Button } from './Button';

export interface ErrorStateProps {
  title?: string;
  message?: string;
  onRetry?: () => void;
  className?: string;
}

export function ErrorState({
  title = 'Something went wrong',
  message,
  onRetry,
  className,
}: ErrorStateProps) {
  return (
    <div
      role="alert"
      className={clsx(
        'flex flex-col items-center justify-center gap-2 p-8 text-center',
        className,
      )}
    >
      <XCircle size={32} className="text-danger mb-1" />
      <h3 className="text-sm font-medium text-ink">{title}</h3>
      {message && <p className="text-xs text-danger/90 max-w-sm">{message}</p>}
      {onRetry && (
        <div className="mt-3">
          <Button variant="secondary" size="sm" onClick={onRetry}>
            Retry
          </Button>
        </div>
      )}
    </div>
  );
}

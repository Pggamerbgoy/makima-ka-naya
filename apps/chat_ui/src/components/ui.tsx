import type { ButtonHTMLAttributes, ReactNode } from 'react';
import { AlertCircle, RotateCcw } from 'lucide-react';

export function Button({
  children,
  className = '',
  type = 'button',
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement>) {
  return (
    <button type={type} className={`mk-btn ${className}`.trim()} {...props}>
      {children}
    </button>
  );
}

export function Toggle({
  checked,
  onChange,
  label,
  disabled = false,
}: {
  checked: boolean;
  onChange: (value: boolean) => void;
  label?: string;
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      aria-label={label}
      role="switch"
      aria-checked={checked}
      disabled={disabled}
      className={`mk-toggle ${checked ? 'is-on' : ''}`}
      onClick={() => onChange(!checked)}
    >
      <span className="mk-toggle-thumb" aria-hidden="true" />
    </button>
  );
}

export function StatusBadge({
  value,
  tone = 'neutral',
}: {
  value: string;
  tone?: 'good' | 'warn' | 'bad' | 'neutral';
}) {
  return (
    <span className={`mk-badge tone-${tone}`}>
      <span className="mk-dot" aria-hidden="true" />
      <span>{value}</span>
    </span>
  );
}

export function SectionHeader({
  eyebrow,
  title,
  description,
  action,
}: {
  eyebrow?: string;
  title: string;
  description?: string;
  action?: ReactNode;
}) {
  return (
    <div className="mk-section-head">
      <div className="mk-section-head-copy">
        {eyebrow && <span className="mk-section-category">{eyebrow}</span>}
        <h3>{title}</h3>
        {description && <p>{description}</p>}
      </div>
      {action && <div className="mk-section-head-action">{action}</div>}
    </div>
  );
}

export function EmptyState({ text, action }: { text: string; action?: ReactNode }) {
  return (
    <div className="mk-empty">
      <span>{text}</span>
      {action}
    </div>
  );
}

export function ErrorState({ text, onRetry }: { text: string; onRetry?: () => void }) {
  return (
    <div className="mk-inline-error" role="alert">
      <AlertCircle size={15} className="shrink-0" aria-hidden="true" />
      <span className="flex-1">{text}</span>
      {onRetry && (
        <Button onClick={onRetry}>
          <RotateCcw size={13} aria-hidden="true" />
          <span>Retry</span>
        </Button>
      )}
    </div>
  );
}

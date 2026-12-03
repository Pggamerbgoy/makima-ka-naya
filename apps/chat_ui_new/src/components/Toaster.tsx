/**
 * Toaster — renders toast notifications with accessible live region.
 * Spec: UI_SPEC.md 4.5. aria-live="polite", max 3 visible, errors persist.
 */
import { AlertTriangle, Check, Info, X, XCircle } from 'lucide-react';
import clsx from 'clsx';
import { useToastStore, type ToastVariant } from './toast';
import { IconButton } from './IconButton';

const variantStyles: Record<ToastVariant, { container: string; iconClass: string }> = {
  default: {
    container: 'bg-overlay border-line text-ink',
    iconClass: 'text-ink-dim',
  },
  ok: {
    container: 'bg-ok/10 border-ok/30 text-ink',
    iconClass: 'text-ok',
  },
  warn: {
    container: 'bg-warn/10 border-warn/30 text-ink',
    iconClass: 'text-warn',
  },
  error: {
    container: 'bg-danger/10 border-danger/30 text-ink',
    iconClass: 'text-danger',
  },
};

function ToastIcon({ variant }: { variant: ToastVariant }) {
  switch (variant) {
    case 'ok':
      return <Check size={16} className="text-ok shrink-0 mt-0.5" />;
    case 'warn':
      return <AlertTriangle size={16} className="text-warn shrink-0 mt-0.5" />;
    case 'error':
      return <XCircle size={16} className="text-danger shrink-0 mt-0.5" />;
    default:
      return <Info size={16} className="text-ink-dim shrink-0 mt-0.5" />;
  }
}

export function Toaster() {
  const { toasts, remove } = useToastStore();

  if (toasts.length === 0) return null;

  return (
    <aside
      role="log"
      aria-live="polite"
      aria-label="Notifications"
      className="fixed bottom-4 right-4 z-[100] flex flex-col gap-2 pointer-events-none items-end"
    >
      {toasts.map((item) => (
        <div
          key={item.id}
          className={clsx(
            'pointer-events-auto flex w-[calc(100vw-2rem)] min-w-0 max-w-[380px] items-start gap-2.5 rounded-md border p-3 text-sm shadow-pop transition-all',
            variantStyles[item.variant].container,
          )}
        >
          <ToastIcon variant={item.variant} />
          <div className="flex-1 text-xs leading-relaxed text-ink break-words">{item.message}</div>
          <IconButton
            label="Dismiss notification"
            size="sm"
            onClick={() => remove(item.id)}
          >
            <X size={12} />
          </IconButton>
        </div>
      ))}
    </aside>
  );
}

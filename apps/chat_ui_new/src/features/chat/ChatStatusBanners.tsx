import { RefreshCw, WifiOff } from 'lucide-react';
import { Button } from '../../components/Button';
import type { ConnectionState } from '../../protocol/events';

interface ChatStatusBannersProps {
  connectionState: ConnectionState;
  hasActiveUnfinishedRun: boolean;
  canRefresh: boolean;
  onRefresh: () => void;
}

export function ChatStatusBanners({
  connectionState,
  hasActiveUnfinishedRun,
  canRefresh,
  onRefresh,
}: ChatStatusBannersProps) {
  return (
    <>
      {connectionState === 'offline' && (
        <div
          role="status"
          className="flex items-center gap-2 border-b border-danger/30 bg-danger/10 px-4 py-2 text-xs text-danger"
        >
          <WifiOff size={14} className="shrink-0" />
          <span>
            Offline — you can keep composing; messages are queued locally until reconnected.
          </span>
        </div>
      )}

      {connectionState === 'reconnecting' && hasActiveUnfinishedRun && (
        <div
          role="status"
          className="flex items-center justify-between gap-2 border-b border-warn/30 bg-warn/10 px-4 py-2 text-xs text-warn"
        >
          <span>Reconnecting, your task continues on the server…</span>
          {canRefresh && (
            <Button
              variant="ghost"
              size="sm"
              onClick={onRefresh}
              leftIcon={<RefreshCw size={12} />}
            >
              Refresh
            </Button>
          )}
        </div>
      )}
    </>
  );
}

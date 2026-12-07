import { useEffect } from 'react';
import clsx from 'clsx';
import { Loader2, Mic, MicOff, Radio, Volume2, VolumeX } from 'lucide-react';
import { useSettings } from '../../state/settings';
import { useVoice, type VoiceStatus } from '../../state/voice';

export interface VoiceControlsProps {
  variant: 'topbar' | 'composer';
  syncSettings?: boolean;
}

function statusBadgeLabel(
  status: VoiceStatus,
  followupRemainingS: number,
  reconnectingAttempt: number | null,
): string {
  if (reconnectingAttempt !== null) return `Reconnecting (${reconnectingAttempt})`;
  switch (status) {
    case 'ambient':
      return 'Wake listening';
    case 'connecting':
      return 'Connecting';
    case 'live':
      return 'Live';
    case 'speaking':
      return 'Speaking';
    case 'followup':
      return `Listening ${followupRemainingS}s`;
    case 'error':
      return 'Voice error';
    default:
      return '';
  }
}

export function VoiceControls({ variant, syncSettings = false }: VoiceControlsProps) {
  const settings = useSettings((s) => s.settings);
  const settingsLoaded = useSettings((s) => s.loaded);

  const status = useVoice((s) => s.status);
  const error = useVoice((s) => s.error);
  const micLevel = useVoice((s) => s.micLevel);
  const followupRemainingS = useVoice((s) => s.followupRemainingS);
  const reconnectingAttempt = useVoice((s) => s.reconnectingAttempt);
  const captureSupported = useVoice((s) => s.captureSupported);
  const ttsSpeaking = useVoice((s) => s.ttsSpeaking);
  const userTranscript = useVoice((s) => s.userTranscript);
  const lastToolEvent = useVoice((s) => s.lastToolEvent);
  const toggleLive = useVoice((s) => s.toggleLive);
  const stopReadAloud = useVoice((s) => s.stopReadAloud);
  const syncWithSettings = useVoice((s) => s.syncWithSettings);

  useEffect(() => {
    if (!syncSettings) return;
    syncWithSettings(settings, settingsLoaded);
  }, [syncSettings, settings, settingsLoaded, syncWithSettings]);

  const isLive =
    status === 'connecting' ||
    status === 'live' ||
    status === 'speaking' ||
    status === 'followup';
  const isAmbient = status === 'ambient';
  const label = statusBadgeLabel(status, followupRemainingS, reconnectingAttempt);

  const buttonTitle = !captureSupported
    ? 'Live voice unavailable (AudioWorklet or microphone unsupported)'
    : isLive
      ? 'Stop live voice'
      : isAmbient
        ? 'Wake word listening active — click to start live voice'
        : 'Start live voice';

  if (variant === 'topbar') {
    return (
      <div className="flex items-center gap-1">
        {ttsSpeaking && (
          <button
            type="button"
            onClick={stopReadAloud}
            aria-label="Stop reading aloud"
            title="Stop reading aloud"
            className="inline-flex h-8 items-center gap-1 rounded-md border border-line bg-raised px-2 text-xs text-accent hover:bg-panel cursor-pointer"
          >
            <VolumeX size={14} />
            <span className="hidden md:inline">Stop audio</span>
          </button>
        )}

        {label && (
          <span
            role="status"
            aria-live="polite"
            title={error ?? label}
            className={clsx(
              'hidden md:inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-[11px]',
              status === 'error'
                ? 'border-danger/40 bg-danger/10 text-danger'
                : isLive
                  ? 'border-accent/40 bg-accent/10 text-accent'
                  : 'border-line bg-raised text-ink-dim',
            )}
          >
            <span
              aria-hidden="true"
              className={clsx(
                'h-1.5 w-1.5 rounded-full bg-current',
                isLive && 'animate-pulse',
              )}
            />
            <span>{label}</span>
          </span>
        )}

        <button
          type="button"
          onClick={() => void toggleLive()}
          disabled={!captureSupported}
          aria-label={buttonTitle}
          aria-pressed={isLive}
          title={buttonTitle}
          className={clsx(
            'inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-md transition-colors cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed',
            isLive
              ? 'bg-accent/15 text-accent hover:bg-accent/25'
              : status === 'error'
                ? 'text-danger hover:bg-raised'
                : isAmbient
                  ? 'text-info hover:bg-raised'
                  : 'text-ink-dim hover:bg-raised hover:text-ink',
          )}
        >
          {status === 'connecting' ? (
            <Loader2 size={16} className="animate-spin" />
          ) : isLive ? (
            <Mic size={16} />
          ) : isAmbient ? (
            <Radio size={16} />
          ) : status === 'error' ? (
            <MicOff size={16} />
          ) : (
            <Mic size={16} />
          )}
        </button>
      </div>
    );
  }

  return (
    <div className="flex items-center gap-1.5">
      {isLive && (
        <span
          aria-hidden="true"
          className="hidden sm:inline-flex items-center gap-1 rounded border border-line bg-panel px-1.5 py-0.5 text-[11px] text-ink-dim max-w-[180px] truncate"
          title={userTranscript || lastToolEvent?.name || label}
        >
          {status === 'speaking' ? (
            <Volume2 size={11} className="text-accent shrink-0" />
          ) : (
            <span
              className="inline-block h-2 w-2 rounded-full bg-accent shrink-0 transition-transform"
              style={{ transform: `scale(${0.75 + Math.min(0.6, micLevel * 0.6)})` }}
            />
          )}
          <span className="truncate">
            {lastToolEvent?.status === 'running'
              ? `Tool: ${lastToolEvent.name}`
              : userTranscript || label}
          </span>
        </span>
      )}

      {ttsSpeaking && !isLive && (
        <button
          type="button"
          onClick={stopReadAloud}
          aria-label="Stop reading aloud"
          title="Stop reading aloud"
          className="inline-flex h-7 items-center gap-1 rounded px-2 text-xs text-accent hover:bg-panel cursor-pointer"
        >
          <VolumeX size={12} />
          <span className="hidden sm:inline">Stop</span>
        </button>
      )}

      <button
        type="button"
        onClick={() => void toggleLive()}
        disabled={!captureSupported}
        aria-label={buttonTitle}
        aria-pressed={isLive}
        title={buttonTitle}
        className={clsx(
          'inline-flex h-7 items-center gap-1 rounded px-2 text-xs transition-colors cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed',
          isLive
            ? 'bg-accent/15 text-accent font-medium hover:bg-accent/25'
            : status === 'error'
              ? 'text-danger hover:bg-panel'
              : isAmbient
                ? 'text-info hover:bg-panel'
                : 'text-ink-dim hover:bg-panel hover:text-ink',
        )}
      >
        {status === 'connecting' ? (
          <Loader2 size={12} className="animate-spin" />
        ) : isLive ? (
          <Mic size={12} />
        ) : isAmbient ? (
          <Radio size={12} />
        ) : (
          <Mic size={12} />
        )}
        <span className="hidden sm:inline">{isLive ? 'Voice On' : 'Voice'}</span>
      </button>
    </div>
  );
}

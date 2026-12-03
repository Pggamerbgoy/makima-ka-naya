import { useCallback, useEffect, useRef, useState } from 'react';
import { Mic, Radio, Sparkles, Square, Volume2 } from 'lucide-react';
import type { UiSettings } from '../types';
import { websocketUrl } from '../api';
import { Button } from './ui';

type WakeRecognizer = {
  continuous: boolean;
  interimResults: boolean;
  lang: string;
  onresult: ((event: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void) | null;
  onend: (() => void) | null;
  onerror: ((event: { error?: string }) => void) | null;
  start: () => void;
  stop: () => void;
};
type WakeRecognizerCtor = new () => WakeRecognizer;

type VoiceState = 'off' | 'ambient' | 'live' | 'speaking' | 'followup' | 'error';

let chimeAudioContext: AudioContext | null = null;

function getChimeAudioContext(): AudioContext | null {
  const AudioCtx =
    window.AudioContext ||
    (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
  if (!AudioCtx) return null;
  if (!chimeAudioContext || chimeAudioContext.state === 'closed') {
    chimeAudioContext = new AudioCtx();
  }
  if (chimeAudioContext.state === 'suspended') {
    void chimeAudioContext.resume().catch(() => {});
  }
  return chimeAudioContext;
}

function playAudioChime(type: 'wake' | 'standby'): void {
  try {
    const ctx = getChimeAudioContext();
    if (!ctx) return;
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = 'sine';
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.onended = () => {
      try {
        osc.disconnect();
        gain.disconnect();
      } catch {
        /* already disconnected */
      }
    };
    const now = ctx.currentTime;
    if (type === 'wake') {
      osc.frequency.setValueAtTime(880, now);
      osc.frequency.exponentialRampToValueAtTime(1320, now + 0.12);
      gain.gain.setValueAtTime(0.16, now);
      gain.gain.exponentialRampToValueAtTime(0.001, now + 0.28);
      osc.start(now);
      osc.stop(now + 0.28);
    } else {
      osc.frequency.setValueAtTime(1320, now);
      osc.frequency.exponentialRampToValueAtTime(880, now + 0.14);
      gain.gain.setValueAtTime(0.11, now);
      gain.gain.exponentialRampToValueAtTime(0.001, now + 0.32);
      osc.start(now);
      osc.stop(now + 0.32);
    }
  } catch {
    /* AudioContext unavailable */
  }
}

export function VoiceControl({
  settings,
  onNotice,
}: {
  settings: UiSettings;
  onNotice?: (message: string) => void;
}) {
  const [state, setState] = useState<VoiceState>('off');
  const [notice, setNotice] = useState('Say Makima or tap to start');
  const [followupSeconds, setFollowupSeconds] = useState(0);

  const socket = useRef<WebSocket | null>(null);
  const stream = useRef<MediaStream | null>(null);
  const audioContext = useRef<AudioContext | null>(null);
  const processor = useRef<AudioWorkletNode | null>(null);
  const wake = useRef<WakeRecognizer | null>(null);
  const voiceReady = useRef(false);
  const nextAudioTime = useRef(0);
  const isSpeaking = useRef(false);
  const stateRef = useRef<VoiceState>('off');
  const followupTimer = useRef<number | null>(null);
  const activeAudioSources = useRef<AudioBufferSourceNode[]>([]);
  const startLiveRef = useRef<() => Promise<void>>(async () => {});

  stateRef.current = state;

  const notify = useCallback(
    (message: string, isToast = false) => {
      setNotice(message);
      if (isToast) onNotice?.(message);
    },
    [onNotice],
  );

  const stopAudioSources = useCallback(() => {
    activeAudioSources.current.forEach((src) => {
      try {
        src.stop();
      } catch {
        /* already stopped */
      }
    });
    activeAudioSources.current = [];
    isSpeaking.current = false;
    nextAudioTime.current = 0;
  }, []);

  const stopWake = useCallback(() => {
    if (wake.current) {
      wake.current.onend = null;
      wake.current.onerror = null;
      wake.current.onresult = null;
      try {
        wake.current.stop();
      } catch {
        /* already stopped */
      }
      wake.current = null;
    }
  }, []);

  const stopLive = useCallback(() => {
    if (followupTimer.current !== null) {
      window.clearInterval(followupTimer.current);
      followupTimer.current = null;
    }
    voiceReady.current = false;
    stopAudioSources();
    processor.current?.disconnect();
    processor.current = null;
    stream.current?.getTracks().forEach((track) => track.stop());
    stream.current = null;
    if (audioContext.current?.state !== 'closed') {
      audioContext.current?.close().catch(() => {});
    }
    audioContext.current = null;
    if (socket.current?.readyState === WebSocket.OPEN) {
      socket.current.send(JSON.stringify({ type: 'stop' }));
    }
    socket.current?.close();
    socket.current = null;
    stopWake();
    setState('off');
    notify('Voice paused');
  }, [notify, stopAudioSources, stopWake]);

  const playPcm = useCallback(
    async (payload: ArrayBuffer | Blob) => {
      const bytes = payload instanceof Blob ? await payload.arrayBuffer() : payload;
      const context = audioContext.current;
      if (!context || context.state === 'closed') return;
      const pcm = new Int16Array(bytes);
      const buffer = context.createBuffer(1, pcm.length, 24000);
      const channel = buffer.getChannelData(0);
      pcm.forEach((value, index) => {
        channel[index] = value / 0x7fff;
      });
      const source = context.createBufferSource();
      source.buffer = buffer;
      source.connect(context.destination);
      const startAt = Math.max(context.currentTime, nextAudioTime.current);
      source.start(startAt);
      nextAudioTime.current = startAt + buffer.duration;

      isSpeaking.current = true;
      setState('speaking');
      notify('Makima speaking');

      activeAudioSources.current.push(source);
      source.onended = () => {
        activeAudioSources.current = activeAudioSources.current.filter((s) => s !== source);
        if (activeAudioSources.current.length === 0) {
          isSpeaking.current = false;
        }
      };
    },
    [notify],
  );

  const startAmbient = useCallback(() => {
    stopLive();
    const constructor =
      (window as unknown as { SpeechRecognition?: WakeRecognizerCtor; webkitSpeechRecognition?: WakeRecognizerCtor })
        .SpeechRecognition ||
      (window as unknown as { webkitSpeechRecognition?: WakeRecognizerCtor }).webkitSpeechRecognition;

    if (!constructor) {
      notify('Ambient mode (direct click)');
      return;
    }

    const recognizer = new constructor();
    recognizer.continuous = true;
    recognizer.interimResults = true;
    recognizer.lang = settings.language === 'hi' ? 'hi-IN' : 'en-IN';

    const wakeWords =
      settings.wake_words && settings.wake_words.length > 0
        ? settings.wake_words.map((w) => w.trim().toLowerCase())
        : ['makima', 'hey makima', 'jarvis', 'suno makima'];

    recognizer.onresult = (event) => {
      const text = Array.from({ length: event.results.length }, (_, index) => event.results[index][0].transcript)
        .join(' ')
        .toLowerCase();

      const matched = wakeWords.some((word) => text.includes(word));
      if (matched && stateRef.current !== 'live' && stateRef.current !== 'speaking') {
        playAudioChime('wake');
        stopWake();
        void startLiveRef.current();
      }
    };

    recognizer.onerror = (ev) => {
      if (ev.error === 'no-speech' || ev.error === 'aborted') return;
      notify('Wake recognizer reconnecting...');
    };

    recognizer.onend = () => {
      if (stateRef.current === 'ambient' || stateRef.current === 'off') {
        window.setTimeout(() => {
          if (wake.current === recognizer && (stateRef.current === 'ambient' || settings.jarvis_mode)) {
            try {
              recognizer.start();
            } catch {
              /* restarting */
            }
          }
        }, 220);
      }
    };

    wake.current = recognizer;
    try {
      recognizer.start();
      setState('ambient');
      notify('Listening for wake word');
    } catch {
      notify('Tap Voice to grant mic access');
    }
  }, [notify, settings.jarvis_mode, settings.language, settings.wake_words, stopLive, stopWake]);

  const startFollowupWindow = useCallback(() => {
    const totalSeconds = Math.round(Math.max(5, settings.followup_window_s || 10));
    setFollowupSeconds(totalSeconds);
    setState('followup');
    notify(`Follow-up window (${totalSeconds}s)`);

    if (followupTimer.current !== null) {
      window.clearInterval(followupTimer.current);
    }

    let remaining = totalSeconds;
    followupTimer.current = window.setInterval(() => {
      remaining -= 1;
      setFollowupSeconds(remaining);
      if (remaining <= 0) {
        if (followupTimer.current !== null) {
          window.clearInterval(followupTimer.current);
          followupTimer.current = null;
        }
        playAudioChime('standby');
        notify('Returning to standby...');
        startAmbient();
      } else {
        notify(`Follow-up window (${remaining}s)`);
      }
    }, 1000);
  }, [notify, settings.followup_window_s, startAmbient]);

  const startLive = useCallback(async () => {
    try {
      if (followupTimer.current !== null) {
        window.clearInterval(followupTimer.current);
        followupTimer.current = null;
      }
      stopWake();
      notify('Connecting Gemini Live...');

      const media = await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      });
      stream.current = media;
      const context = new AudioContext();
      await context.resume();
      audioContext.current = context;

      const ws = new WebSocket(websocketUrl('/ws/voice'));
      ws.binaryType = 'arraybuffer';
      socket.current = ws;

      ws.onopen = () => {
        ws.send(
          JSON.stringify({
            type: 'start',
            model: settings.voice_model || undefined,
            voice_name: settings.voice_name || 'Aoede',
          }),
        );
      };

      ws.onmessage = (event) => {
        if (typeof event.data !== 'string') {
          void playPcm(event.data);
          return;
        }
        try {
          const message = JSON.parse(event.data) as {
            type: string; message?: string; text?: string; role?: string; result?: string;
          };
          if (message.type === 'voice_ready') {
            voiceReady.current = true;
            setState('live');
            notify('Listening');
          } else if (message.type === 'text') {
            notify(message.text || 'Listening');
          } else if (message.type === 'transcription') {
            notify(message.text ? `${message.role === 'user' ? 'You' : 'Makima'}: ${message.text}` : 'Listening');
          } else if (message.type === 'background_task_result') {
            if (message.status === 'failed') notify(message.message || 'Background task failed', true);
          } else if (message.type === 'voice_reconnecting') {
            notify('Resuming voice connection...');
          } else if (message.type === 'turn_complete') {
            startFollowupWindow();
          } else if (message.type === 'interrupted') {
            stopAudioSources();
            setState('live');
            notify('Listening');
          } else if (message.type === 'voice_error') {
            setState('error');
            notify(message.message || 'Gemini Live connection failed', true);
          }
        } catch {
          setState('error');
          notify('Invalid voice response', true);
        }
      };

      ws.onerror = () => {
        setState('error');
        notify('Gemini Live connection failed', true);
      };

      ws.onclose = () => {
        if (socket.current === ws) {
          socket.current = null;
          voiceReady.current = false;
          if (
            stateRef.current === 'live' ||
            stateRef.current === 'speaking' ||
            stateRef.current === 'followup'
          ) {
            stopAudioSources();
            processor.current?.disconnect();
            processor.current = null;
            stream.current?.getTracks().forEach((track) => track.stop());
            stream.current = null;
            if (audioContext.current && audioContext.current.state !== 'closed') {
              audioContext.current.close().catch(() => {});
            }
            audioContext.current = null;
            setState('error');
            notify('Voice connection closed', true);
          }
        }
      };

      const source = context.createMediaStreamSource(media);
      await context.audioWorklet.addModule(`${import.meta.env.BASE_URL}voice-capture.worklet.js`);
      const node = new AudioWorkletNode(context, 'makima-voice-capture', {
        numberOfInputs: 1,
        numberOfOutputs: 1,
        outputChannelCount: [1],
      });
      const silent = context.createGain();
      silent.gain.value = 0;
      source.connect(node);
      node.connect(silent);
      silent.connect(context.destination);

      node.port.onmessage = (event: MessageEvent<{ pcm: ArrayBuffer; rms: number }>) => {
        const { pcm, rms } = event.data;
        if (stateRef.current === 'followup' && rms > 0.035) {
          if (followupTimer.current !== null) {
            window.clearInterval(followupTimer.current);
            followupTimer.current = null;
          }
          setState('live');
          notify('Listening');
        }

        if (voiceReady.current && ws.readyState === WebSocket.OPEN) {
          ws.send(pcm);
        }
      };

      processor.current = node;
    } catch (error) {
      voiceReady.current = false;
      processor.current?.disconnect();
      processor.current = null;
      stream.current?.getTracks().forEach((track) => track.stop());
      stream.current = null;
      if (audioContext.current && audioContext.current.state !== 'closed') {
        audioContext.current.close().catch(() => {});
      }
      audioContext.current = null;
      socket.current?.close();
      socket.current = null;
      setState('error');
      notify(
        error instanceof DOMException && error.name === 'NotAllowedError'
          ? 'Microphone permission required'
          : 'Voice connection failed',
        true,
      );
    }
  }, [notify, playPcm, settings.voice_model, settings.voice_name, startFollowupWindow, stopAudioSources, stopWake]);

  startLiveRef.current = startLive;

  useEffect(() => {
    if (settings.jarvis_mode && settings.auto_listen_on_start) {
      startAmbient();
    }
    return () => {
      stopLive();
    };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const active = state === 'ambient' || state === 'live' || state === 'speaking' || state === 'followup';

  const handleClick = () => {
    if (state === 'live' || state === 'speaking' || state === 'followup') {
      startAmbient();
    } else {
      void startLive();
    }
  };

  const title =
    state === 'live'
      ? 'Live voice active (click to standby)'
      : state === 'speaking'
        ? 'Makima speaking (click to pause)'
        : state === 'followup'
          ? `Follow-up window ${followupSeconds}s (click to standby)`
          : state === 'ambient'
            ? 'Ambient wake listener active (click to talk)'
            : 'Start voice conversation';

  return (
    <div className="mk-voice-wrap">
      <Button
        className={`mk-voice-btn ${active ? `voice-${state}` : ''}`}
        title={title}
        aria-label={title}
        aria-pressed={active}
        onClick={handleClick}
      >
        {state === 'speaking' ? (
          <Volume2 size={14} aria-hidden="true" />
        ) : state === 'followup' ? (
          <Sparkles size={14} aria-hidden="true" />
        ) : state === 'ambient' ? (
          <Radio size={14} aria-hidden="true" />
        ) : (
          <Mic size={14} aria-hidden="true" />
        )}
        <span>
          {state === 'speaking'
            ? 'Speaking'
            : state === 'followup'
              ? `Follow-up ${followupSeconds}s`
              : state === 'live'
                ? 'Live'
                : state === 'ambient'
                  ? 'Standby'
                  : 'Voice'}
        </span>
      </Button>
      {active && notice && state !== 'ambient' && (
        <span className="mk-voice-hint" title={notice}>{notice}</span>
      )}
      {state === 'error' && (
        <Button onClick={() => void startLive()} title="Retry voice connection">
          <Square size={12} aria-hidden="true" />
          <span>Retry voice</span>
        </Button>
      )}
    </div>
  );
}

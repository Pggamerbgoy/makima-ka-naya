import { create } from 'zustand';
import { toast } from '../components/toast';
import { resolveVoiceWsUrl } from '../protocol/api';
import type { VoiceClientFrame, VoiceServerEvent } from '../protocol/events';
import { parseVoiceServerEvent } from '../protocol/guards';
import type { UiSettings } from '../protocol/types';
import { useSettings } from './settings';
import { useUi } from './ui';

export type VoiceStatus =
  | 'off'
  | 'ambient'
  | 'connecting'
  | 'live'
  | 'speaking'
  | 'followup'
  | 'error';

interface SpeechRecognitionAlternativeLike {
  transcript: string;
}

interface SpeechRecognitionResultLike {
  readonly length: number;
  [index: number]: SpeechRecognitionAlternativeLike | undefined;
}

interface SpeechRecognitionResultListLike {
  readonly length: number;
  [index: number]: SpeechRecognitionResultLike | undefined;
}

interface SpeechRecognitionEventLike {
  readonly resultIndex: number;
  readonly results: SpeechRecognitionResultListLike;
}

interface SpeechRecognitionErrorEventLike {
  readonly error: string;
}

interface SpeechRecognitionLike {
  continuous: boolean;
  interimResults: boolean;
  lang: string;
  onresult: ((ev: SpeechRecognitionEventLike) => void) | null;
  onerror: ((ev: SpeechRecognitionErrorEventLike) => void) | null;
  onend: (() => void) | null;
  start(): void;
  stop(): void;
  abort(): void;
}

type SpeechRecognitionCtor = new () => SpeechRecognitionLike;

interface VoiceWindowGlobals {
  AudioContext?: typeof AudioContext;
  webkitAudioContext?: typeof AudioContext;
  SpeechRecognition?: SpeechRecognitionCtor;
  webkitSpeechRecognition?: SpeechRecognitionCtor;
}

function getWindowGlobals(): VoiceWindowGlobals {
  if (typeof window === 'undefined') return {};
  return window as unknown as VoiceWindowGlobals;
}

function getAudioContextCtor(): typeof AudioContext | null {
  const g = getWindowGlobals();
  return g.AudioContext ?? g.webkitAudioContext ?? null;
}

function getSpeechRecognitionCtor(): SpeechRecognitionCtor | null {
  const g = getWindowGlobals();
  return g.SpeechRecognition ?? g.webkitSpeechRecognition ?? null;
}

function detectCaptureSupported(): boolean {
  return (
    typeof window !== 'undefined' &&
    typeof AudioWorkletNode !== 'undefined' &&
    Boolean(typeof navigator !== 'undefined' && navigator.mediaDevices?.getUserMedia) &&
    getAudioContextCtor() !== null
  );
}

function detectAmbientSupported(): boolean {
  return getSpeechRecognitionCtor() !== null;
}

function detectTtsSupported(): boolean {
  return (
    typeof window !== 'undefined' &&
    'speechSynthesis' in window &&
    typeof SpeechSynthesisUtterance !== 'undefined'
  );
}

function clamp(val: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, val));
}

function sanitizeOptionalVoiceSetting(value: string | undefined): string | undefined {
  const trimmed = (value ?? '').trim();
  if (!trimmed) return undefined;
  const lower = trimmed.toLowerCase();
  if (lower === 'default' || lower === 'standard') return undefined;
  return trimmed;
}

function stripMarkdownForSpeech(raw: string): string {
  return raw
    .replace(/```[\s\S]*?```/g, ' code block omitted ')
    .replace(/`([^`]+)`/g, '$1')
    .replace(/!\[([^\]]*)\]\([^)]+\)/g, '$1')
    .replace(/\[([^\]]+)\]\([^)]+\)/g, '$1')
    .replace(/[#>*_~|-]+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}

function resolveSpeechLang(langSetting: UiSettings['language']): string {
  if (langSetting === 'hi') return 'hi-IN';
  if (langSetting === 'en') return 'en-US';
  if (typeof navigator !== 'undefined' && navigator.language) {
    return navigator.language;
  }
  return 'en-US';
}

export interface VoiceState {
  status: VoiceStatus;
  error: string | null;
  model: string | null;
  voiceName: string | null;
  sessionId: string | null;
  userTranscript: string;
  assistantTranscript: string;
  micLevel: number;
  followupRemainingS: number;
  reconnectingAttempt: number | null;
  ambientSupported: boolean;
  captureSupported: boolean;
  ttsSupported: boolean;
  ttsSpeaking: boolean;
  backgroundTaskStatus: string | null;
  lastTurnCompletedSeq: number;
  lastToolEvent: { name: string; status: 'running' | 'completed' | 'cancelled' } | null;

  startLive: (userInitiated?: boolean) => Promise<void>;
  stopLive: (opts?: { returnToAmbient?: boolean; preserveError?: boolean }) => void;
  toggleLive: () => Promise<void>;
  startAmbient: () => void;
  stopAmbient: () => void;
  speakIfReadAloud: (text: string) => void;
  stopReadAloud: () => void;
  syncWithSettings: (settings: UiSettings, loaded: boolean) => void;
  destroy: () => void;
}

// Module-level Web Audio / WebSocket / Speech handles
let voiceWs: WebSocket | null = null;
let pingTimer: ReturnType<typeof setInterval> | null = null;
let followupTimer: ReturnType<typeof setInterval> | null = null;
let ambientRestartTimer: ReturnType<typeof setTimeout> | null = null;

let captureCtx: AudioContext | null = null;
let captureStream: MediaStream | null = null;
let captureSource: MediaStreamAudioSourceNode | null = null;
let captureWorklet: AudioWorkletNode | null = null;
let silentGain: GainNode | null = null;

let playbackCtx: AudioContext | null = null;
let nextPlayTime = 0;
const activeSources = new Set<AudioBufferSourceNode>();
let playbackEpoch = 0;
let playbackChain: Promise<void> = Promise.resolve();
let pendingTurnComplete = false;

let recognition: SpeechRecognitionLike | null = null;
let ambientWanted = false;
let liveSeq = 0;
let lastMicLevelEmitMs = 0;
let hasHandledInitialLoad = false;
let lastSettingsKey = '';

function clearTimers() {
  if (pingTimer !== null) {
    clearInterval(pingTimer);
    pingTimer = null;
  }
  if (followupTimer !== null) {
    clearInterval(followupTimer);
    followupTimer = null;
  }
}

function clearAmbientTimer() {
  if (ambientRestartTimer !== null) {
    clearTimeout(ambientRestartTimer);
    ambientRestartTimer = null;
  }
}

function flushPlayback() {
  playbackEpoch += 1;
  playbackChain = Promise.resolve();
  nextPlayTime = 0;
  pendingTurnComplete = false;
  for (const src of activeSources) {
    try {
      src.onended = null;
      src.stop();
      src.disconnect();
    } catch {
      /* already stopped */
    }
  }
  activeSources.clear();
}

function cleanupCaptureGraph() {
  if (captureWorklet) {
    try {
      captureWorklet.port.postMessage({ type: 'stop' });
      captureWorklet.port.onmessage = null;
      captureWorklet.disconnect();
    } catch {
      /* ignore */
    }
    captureWorklet = null;
  }
  if (captureSource) {
    try {
      captureSource.disconnect();
    } catch {
      /* ignore */
    }
    captureSource = null;
  }
  if (silentGain) {
    try {
      silentGain.disconnect();
    } catch {
      /* ignore */
    }
    silentGain = null;
  }
  if (captureStream) {
    for (const track of captureStream.getTracks()) {
      try {
        track.stop();
      } catch {
        /* ignore */
      }
    }
    captureStream = null;
  }
  if (captureCtx) {
    const ctxToClose = captureCtx;
    captureCtx = null;
    try {
      void ctxToClose.close().catch(() => {});
    } catch {
      /* ignore */
    }
  }
}

function closeSocket(sendStopFrame: boolean) {
  const ws = voiceWs;
  voiceWs = null;
  if (!ws) return;
  ws.onopen = null;
  ws.onmessage = null;
  ws.onerror = null;
  ws.onclose = null;
  if (sendStopFrame && ws.readyState === WebSocket.OPEN) {
    try {
      const frame: VoiceClientFrame = { type: 'stop' };
      ws.send(JSON.stringify(frame));
    } catch {
      /* ignore */
    }
  }
  try {
    if (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING) {
      ws.close();
    }
  } catch {
    /* ignore */
  }
}

function stopRecognitionInstance() {
  clearAmbientTimer();
  const rec = recognition;
  recognition = null;
  if (!rec) return;
  rec.onresult = null;
  rec.onerror = null;
  rec.onend = null;
  try {
    rec.stop();
  } catch {
    try {
      rec.abort();
    } catch {
      /* ignore */
    }
  }
}

async function ensurePlaybackCtx(resumeIfSuspended: boolean): Promise<AudioContext | null> {
  const AudioCtx = getAudioContextCtor();
  if (!AudioCtx) return null;
  if (!playbackCtx || playbackCtx.state === 'closed') {
    playbackCtx = new AudioCtx();
    nextPlayTime = 0;
  }
  if (resumeIfSuspended && playbackCtx.state === 'suspended') {
    try {
      await playbackCtx.resume();
    } catch {
      /* autoplay policy may prevent resume without gesture */
    }
  }
  return playbackCtx;
}

export const useVoice = create<VoiceState>((set, get) => {
  const stopFollowupTimer = () => {
    if (followupTimer !== null) {
      clearInterval(followupTimer);
      followupTimer = null;
    }
  };

  const enterFollowupOrLive = () => {
    if (!voiceWs || voiceWs.readyState !== WebSocket.OPEN) return;
    const settings = useSettings.getState().settings;
    if (!settings.jarvis_mode) {
      stopFollowupTimer();
      set({ status: 'live', followupRemainingS: 0 });
      return;
    }
    stopFollowupTimer();
    const initialSeconds = clamp(Math.round(settings.followup_window_s || 10), 1, 30);
    set({ status: 'followup', followupRemainingS: initialSeconds });

    followupTimer = setInterval(() => {
      const current = get();
      if (current.status !== 'followup') {
        stopFollowupTimer();
        return;
      }
      if (current.followupRemainingS <= 1) {
        stopFollowupTimer();
        const wakeEnabled = useSettings.getState().settings.wake_word_enabled;
        get().stopLive({ returnToAmbient: wakeEnabled });
        return;
      }
      set({ followupRemainingS: current.followupRemainingS - 1 });
    }, 1000);
  };

  const resetFollowupIfActive = () => {
    if (get().status === 'followup') {
      stopFollowupTimer();
      set({ status: 'live', followupRemainingS: 0 });
    }
  };

  const enqueuePcm24Audio = (raw: ArrayBuffer | Blob): Promise<void> => {
    const myEpoch = playbackEpoch;
    const run = async () => {
      if (myEpoch !== playbackEpoch) return;
      let buf: ArrayBuffer;
      if (raw instanceof Blob) {
        try {
          buf = await raw.arrayBuffer();
        } catch {
          return;
        }
        if (myEpoch !== playbackEpoch) return;
      } else {
        buf = raw;
      }

      const sampleCount = Math.floor(buf.byteLength / 2);
      if (sampleCount <= 0) return;

      const ctx = await ensurePlaybackCtx(true);
      if (!ctx || myEpoch !== playbackEpoch) return;

      const view = new DataView(buf);
      const samples = new Float32Array(sampleCount);
      for (let i = 0; i < sampleCount; i++) {
        samples[i] = view.getInt16(i * 2, true) / 32768;
      }

      const audioBuffer = ctx.createBuffer(1, sampleCount, 24000);
      audioBuffer.copyToChannel(samples, 0);

      const speed = clamp(useSettings.getState().settings.voice_speed || 1.0, 0.5, 2.0);
      const source = ctx.createBufferSource();
      source.buffer = audioBuffer;
      source.playbackRate.value = speed;
      source.connect(ctx.destination);

      const startAt = Math.max(ctx.currentTime, nextPlayTime);
      nextPlayTime = startAt + audioBuffer.duration / speed;

      activeSources.add(source);
      stopFollowupTimer();
      const curStatus = get().status;
      if (curStatus === 'live' || curStatus === 'followup' || curStatus === 'connecting') {
        set({ status: 'speaking', followupRemainingS: 0 });
      }

      source.onended = () => {
        activeSources.delete(source);
        try {
          source.disconnect();
        } catch {
          /* ignore */
        }
        if (myEpoch !== playbackEpoch) return;
        if (activeSources.size === 0) {
          nextPlayTime = 0;
          if (pendingTurnComplete) {
            pendingTurnComplete = false;
            enterFollowupOrLive();
          } else if (get().status === 'speaking') {
            set({ status: 'live' });
          }
        }
      };

      try {
        source.start(startAt);
      } catch {
        activeSources.delete(source);
      }
    };

    const next = playbackChain.then(run, run);
    playbackChain = next;
    return next;
  };

  const attachCaptureGraph = (ws: WebSocket, seq: number): boolean => {
    if (seq !== liveSeq || !captureCtx || !captureStream) return false;
    if (captureWorklet) return true;
    try {
      const source = captureCtx.createMediaStreamSource(captureStream);
      const worklet = new AudioWorkletNode(captureCtx, 'pcm-capture-processor');
      const gain = captureCtx.createGain();
      gain.gain.value = 0;

      worklet.port.onmessage = (evt: MessageEvent<{ type?: string; pcm16?: ArrayBuffer; rms?: number }>) => {
        if (seq !== liveSeq) return;
        const payload = evt.data;
        if (!payload || payload.type !== 'audio' || !(payload.pcm16 instanceof ArrayBuffer)) {
          return;
        }
        const rms = typeof payload.rms === 'number' && Number.isFinite(payload.rms) ? payload.rms : 0;
        const now = Date.now();
        if (now - lastMicLevelEmitMs >= 90) {
          lastMicLevelEmitMs = now;
          set({ micLevel: clamp(rms * 4, 0, 1) });
        }
        if (rms > 0.025) {
          resetFollowupIfActive();
        }
        if (ws.readyState === WebSocket.OPEN) {
          ws.send(payload.pcm16);
        }
      };

      source.connect(worklet);
      worklet.connect(gain);
      gain.connect(captureCtx.destination);

      captureSource = source;
      captureWorklet = worklet;
      silentGain = gain;
      return true;
    } catch {
      get().stopLive({ returnToAmbient: false, preserveError: true });
      set({ status: 'error', error: 'Unable to attach microphone audio processor.' });
      return false;
    }
  };

  const handleVoiceEvent = (event: VoiceServerEvent, ws: WebSocket, seq: number) => {
    if (seq !== liveSeq) return;

    switch (event.type) {
      case 'voice_ready': {
        if (!attachCaptureGraph(ws, seq) || seq !== liveSeq) return;
        set({
          status: activeSources.size > 0 ? 'speaking' : 'live',
          error: null,
          model: event.model,
          voiceName: event.voice_name ?? null,
          sessionId: event.session_id ?? get().sessionId,
          reconnectingAttempt: null,
        });
        break;
      }

      case 'voice_reconnecting': {
        set({ reconnectingAttempt: event.attempt });
        break;
      }

      case 'voice_stopped': {
        if (voiceWs === ws) {
          const wakeEnabled = useSettings.getState().settings.wake_word_enabled;
          get().stopLive({ returnToAmbient: wakeEnabled });
        }
        break;
      }

      case 'voice_pong':
        break;

      case 'voice_error': {
        const msg = event.message || 'Voice session error';
        toast.error(msg);
        get().stopLive({ returnToAmbient: false, preserveError: true });
        set({ status: 'error', error: msg });
        break;
      }

      case 'text': {
        if (event.text) {
          set((s) => ({
            assistantTranscript: s.assistantTranscript
              ? `${s.assistantTranscript} ${event.text}`.trim()
              : (event.text ?? ''),
          }));
        }
        break;
      }

      case 'transcription': {
        if (event.role === 'user') {
          resetFollowupIfActive();
          set({ userTranscript: event.text });
        } else {
          set({ assistantTranscript: event.text });
        }
        break;
      }

      case 'turn_complete': {
        set((s) => ({
          lastTurnCompletedSeq: s.lastTurnCompletedSeq + 1,
          sessionId: event.session_id ?? s.sessionId,
        }));
        if (activeSources.size > 0) {
          pendingTurnComplete = true;
        } else {
          enterFollowupOrLive();
        }
        break;
      }

      case 'interrupted': {
        flushPlayback();
        if (get().status === 'speaking' || get().status === 'followup') {
          set({ status: 'live', followupRemainingS: 0 });
        }
        break;
      }

      case 'session_resumption_update':
        break;

      case 'tool_call': {
        set({ lastToolEvent: { name: event.name, status: 'running' } });
        break;
      }

      case 'tool_result': {
        set({ lastToolEvent: { name: event.name, status: 'completed' } });
        break;
      }

      case 'tool_call_cancellation': {
        set({ lastToolEvent: null });
        break;
      }

      case 'background_task_result': {
        const summary = event.message || `${event.status}: ${event.task_id}`;
        set({ backgroundTaskStatus: summary });
        if (event.status === 'failed') {
          toast.error(`Background task failed: ${summary}`);
        } else if (event.status === 'completed') {
          toast.ok('Voice background task completed');
        }
        break;
      }
    }
  };

  return {
    status: 'off',
    error: null,
    model: null,
    voiceName: null,
    sessionId: null,
    userTranscript: '',
    assistantTranscript: '',
    micLevel: 0,
    followupRemainingS: 0,
    reconnectingAttempt: null,
    ambientSupported: detectAmbientSupported(),
    captureSupported: detectCaptureSupported(),
    ttsSupported: detectTtsSupported(),
    ttsSpeaking: false,
    backgroundTaskStatus: null,
    lastTurnCompletedSeq: 0,
    lastToolEvent: null,

    startLive: async (userInitiated = true) => {
      const curStatus = get().status;
      if (
        curStatus === 'connecting' ||
        curStatus === 'live' ||
        curStatus === 'speaking' ||
        curStatus === 'followup'
      ) {
        return;
      }

      if (!detectCaptureSupported()) {
        const msg = 'Live voice capture requires AudioWorklet and microphone access.';
        if (userInitiated) toast.warn(msg);
        set({ captureSupported: false, error: userInitiated ? msg : null });
        return;
      }

      get().stopReadAloud();
      get().stopAmbient();

      const seq = ++liveSeq;
      const settings = useSettings.getState().settings;
      const activeSessionId = useUi.getState().activeSessionId;

      set({
        status: 'connecting',
        error: null,
        userTranscript: '',
        assistantTranscript: '',
        micLevel: 0,
        followupRemainingS: 0,
        reconnectingAttempt: null,
        sessionId: activeSessionId,
        lastToolEvent: null,
      });

      const AudioCtx = getAudioContextCtor();
      if (!AudioCtx) {
        set({ status: 'off', captureSupported: false });
        return;
      }

      let stream: MediaStream;
      try {
        stream = await navigator.mediaDevices.getUserMedia({
          audio: {
            echoCancellation: true,
            noiseSuppression: true,
            autoGainControl: true,
          },
        });
      } catch (err: unknown) {
        if (seq !== liveSeq) return;
        const msg =
          err instanceof Error && err.message
            ? `Microphone access failed: ${err.message}`
            : 'Microphone permission denied or unavailable.';
        if (userInitiated) {
          toast.error(msg);
          set({ status: 'error', error: msg });
        } else {
          set({ status: 'off', error: null });
        }
        return;
      }

      if (seq !== liveSeq) {
        for (const t of stream.getTracks()) {
          try {
            t.stop();
          } catch {
            /* ignore */
          }
        }
        return;
      }
      captureStream = stream;

      let ctx: AudioContext | null = null;
      try {
        ctx = new AudioCtx();
        captureCtx = ctx;
        if (ctx.state === 'suspended') {
          await ctx.resume();
        }
        await ctx.audioWorklet.addModule('/audio/pcm-capture-worklet.js');
      } catch (err: unknown) {
        if (seq !== liveSeq) {
          for (const t of stream.getTracks()) {
            try {
              t.stop();
            } catch {
              /* ignore */
            }
          }
          if (captureStream === stream) captureStream = null;
          if (ctx) {
            if (captureCtx === ctx) captureCtx = null;
            if (ctx.state !== 'closed') {
              try {
                void ctx.close().catch(() => {});
              } catch {
                /* ignore */
              }
            }
          }
          return;
        }
        cleanupCaptureGraph();
        const msg =
          err instanceof Error && err.message
            ? `Voice audio setup failed: ${err.message}`
            : 'Failed to load audio capture worklet.';
        if (userInitiated) {
          toast.error(msg);
          set({ status: 'error', error: msg });
        } else {
          set({ status: 'off', error: null });
        }
        return;
      }

      if (seq !== liveSeq) {
        for (const t of stream.getTracks()) {
          try {
            t.stop();
          } catch {
            /* ignore */
          }
        }
        if (captureStream === stream) captureStream = null;
        if (captureCtx === ctx) captureCtx = null;
        if (ctx.state !== 'closed') {
          try {
            void ctx.close().catch(() => {});
          } catch {
            /* ignore */
          }
        }
        return;
      }

      if (userInitiated) {
        void ensurePlaybackCtx(true);
      }

      let ws: WebSocket;
      try {
        ws = new WebSocket(resolveVoiceWsUrl(settings.ws_url));
        ws.binaryType = 'arraybuffer';
      } catch (err: unknown) {
        cleanupCaptureGraph();
        const msg = err instanceof Error ? err.message : 'Invalid voice WebSocket URL.';
        if (userInitiated) {
          toast.error(msg);
          set({ status: 'error', error: msg });
        } else {
          set({ status: 'off', error: null });
        }
        return;
      }

      voiceWs = ws;

      ws.onopen = () => {
        if (seq !== liveSeq || voiceWs !== ws) return;
        const startFrame: VoiceClientFrame = { type: 'start' };
        const currentSession = useUi.getState().activeSessionId;
        if (currentSession) startFrame.session_id = currentSession;
        const model = sanitizeOptionalVoiceSetting(settings.voice_model);
        if (model) startFrame.model = model;
        const voiceName = sanitizeOptionalVoiceSetting(settings.voice_name);
        if (voiceName) startFrame.voice_name = voiceName;

        try {
          ws.send(JSON.stringify(startFrame));
        } catch {
          get().stopLive({ returnToAmbient: false, preserveError: true });
          set({ status: 'error', error: 'Failed to send voice start frame.' });
          return;
        }

        clearTimers();
        pingTimer = setInterval(() => {
          if (voiceWs === ws && ws.readyState === WebSocket.OPEN) {
            try {
              const pingFrame: VoiceClientFrame = { type: 'ping' };
              ws.send(JSON.stringify(pingFrame));
            } catch {
              /* ignore */
            }
          }
        }, 20_000);
      };

      ws.onmessage = (evt: MessageEvent) => {
        if (seq !== liveSeq || voiceWs !== ws) return;
        if (evt.data instanceof ArrayBuffer || evt.data instanceof Blob) {
          void enqueuePcm24Audio(evt.data);
          return;
        }
        let raw: unknown;
        try {
          raw = JSON.parse(String(evt.data));
        } catch {
          return;
        }
        const parsed = parseVoiceServerEvent(raw);
        if (parsed) {
          handleVoiceEvent(parsed, ws, seq);
        }
      };

      ws.onerror = () => {
        if (seq !== liveSeq || voiceWs !== ws) return;
        const msg = 'Voice WebSocket connection failed.';
        if (userInitiated) toast.error(msg);
        get().stopLive({ returnToAmbient: false, preserveError: true });
        set({ status: 'error', error: msg });
      };

      ws.onclose = () => {
        if (seq !== liveSeq || voiceWs !== ws) return;
        const wakeEnabled = useSettings.getState().settings.wake_word_enabled;
        get().stopLive({ returnToAmbient: wakeEnabled });
      };
    },

    stopLive: (opts) => {
      liveSeq += 1;
      clearTimers();
      flushPlayback();
      closeSocket(true);
      cleanupCaptureGraph();

      const preserveError = Boolean(opts?.preserveError);
      const returnToAmbient = Boolean(opts?.returnToAmbient) && !preserveError;

      set((s) => ({
        status: preserveError ? 'error' : 'off',
        error: preserveError ? s.error : null,
        micLevel: 0,
        followupRemainingS: 0,
        reconnectingAttempt: null,
        lastToolEvent: null,
      }));

      if (returnToAmbient && useSettings.getState().settings.wake_word_enabled) {
        get().startAmbient();
      }
    },

    toggleLive: async () => {
      const st = get().status;
      if (st === 'connecting' || st === 'live' || st === 'speaking' || st === 'followup') {
        get().stopLive({ returnToAmbient: useSettings.getState().settings.wake_word_enabled });
      } else {
        await get().startLive(true);
      }
    },

    startAmbient: () => {
      const Ctor = getSpeechRecognitionCtor();
      if (!Ctor) {
        ambientWanted = false;
        set({ ambientSupported: false });
        return;
      }
      const st = get().status;
      if (st === 'connecting' || st === 'live' || st === 'speaking' || st === 'followup') {
        return;
      }

      ambientWanted = true;
      stopRecognitionInstance();

      const settings = useSettings.getState().settings;
      const rec = new Ctor();
      rec.continuous = true;
      rec.interimResults = true;
      rec.lang = resolveSpeechLang(settings.language);
      recognition = rec;

      rec.onresult = (ev) => {
        if (recognition !== rec) return;
        const wakeWords = useSettings
          .getState()
          .settings.wake_words.map((w) => w.trim().toLowerCase())
          .filter(Boolean);
        if (wakeWords.length === 0) return;

        let combined = '';
        for (let i = ev.resultIndex; i < ev.results.length; i++) {
          const item = ev.results[i];
          const alt = item?.[0];
          if (alt?.transcript) {
            combined += ` ${alt.transcript}`;
          }
        }
        const normalized = combined.trim().toLowerCase();
        if (!normalized) return;

        if (wakeWords.some((phrase) => normalized.includes(phrase))) {
          ambientWanted = false;
          stopRecognitionInstance();
          void get().startLive(false);
        }
      };

      rec.onerror = (ev) => {
        if (recognition !== rec) return;
        const code = ev.error;
        if (code === 'not-allowed' || code === 'service-not-allowed' || code === 'audio-capture') {
          ambientWanted = false;
          stopRecognitionInstance();
          set({ status: 'off' });
        }
      };

      rec.onend = () => {
        if (recognition !== rec) return;
        recognition = null;
        if (
          ambientWanted &&
          useSettings.getState().settings.wake_word_enabled &&
          get().status === 'ambient'
        ) {
          clearAmbientTimer();
          ambientRestartTimer = setTimeout(() => {
            if (ambientWanted && get().status === 'ambient') {
              get().startAmbient();
            }
          }, 500);
        } else if (get().status === 'ambient') {
          set({ status: 'off' });
        }
      };

      try {
        rec.start();
        set({ status: 'ambient', error: null });
      } catch {
        ambientWanted = false;
        recognition = null;
        set({ status: 'off' });
      }
    },

    stopAmbient: () => {
      ambientWanted = false;
      stopRecognitionInstance();
      if (get().status === 'ambient') {
        set({ status: 'off' });
      }
    },

    speakIfReadAloud: (text: string) => {
      const settings = useSettings.getState().settings;
      if (!settings.read_aloud) return;
      const st = get().status;
      if (st === 'connecting' || st === 'live' || st === 'speaking' || st === 'followup') {
        return;
      }
      if (!detectTtsSupported()) return;

      const spoken = stripMarkdownForSpeech(text);
      if (!spoken) return;

      try {
        window.speechSynthesis.cancel();
        const utterance = new SpeechSynthesisUtterance(spoken);
        utterance.rate = clamp(settings.voice_speed || 1.0, 0.5, 2.0);
        utterance.lang = resolveSpeechLang(settings.language);
        utterance.onstart = () => set({ ttsSpeaking: true });
        utterance.onend = () => set({ ttsSpeaking: false });
        utterance.onerror = () => set({ ttsSpeaking: false });
        window.speechSynthesis.speak(utterance);
      } catch {
        set({ ttsSpeaking: false });
      }
    },

    stopReadAloud: () => {
      if (!detectTtsSupported()) return;
      try {
        window.speechSynthesis.cancel();
      } catch {
        /* ignore */
      }
      if (get().ttsSpeaking) {
        set({ ttsSpeaking: false });
      }
    },

    syncWithSettings: (settings: UiSettings, loaded: boolean) => {
      if (!loaded) return;

      const key = `${settings.wake_word_enabled}|${settings.wake_words.join(',')}|${settings.language}|${settings.auto_listen_on_start}|${settings.read_aloud}`;
      if (key === lastSettingsKey) return;
      lastSettingsKey = key;

      if (!settings.read_aloud) {
        get().stopReadAloud();
      }

      if (!hasHandledInitialLoad) {
        hasHandledInitialLoad = true;
        if (settings.auto_listen_on_start) {
          if (settings.wake_word_enabled && detectAmbientSupported()) {
            get().startAmbient();
          } else if (detectCaptureSupported()) {
            void get().startLive(false);
          }
          return;
        }
      }

      const st = get().status;
      if (settings.wake_word_enabled) {
        if (st === 'off' && detectAmbientSupported()) {
          get().startAmbient();
        } else if (st === 'ambient') {
          get().startAmbient();
        }
      } else if (st === 'ambient') {
        get().stopAmbient();
      }
    },

    destroy: () => {
      get().stopReadAloud();
      get().stopAmbient();
      get().stopLive({ returnToAmbient: false });
      if (playbackCtx) {
        const ctx = playbackCtx;
        playbackCtx = null;
        try {
          void ctx.close().catch(() => {});
        } catch {
          /* ignore */
        }
      }
      hasHandledInitialLoad = false;
      lastSettingsKey = '';
    },
  };
});

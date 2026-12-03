/**
 * WebSocket Connection Manager.
 * Spec: UI_SPEC.md 6.1 to 6.5, 7, 8.
 * Single socket, backoff (1, 2, 4, 8, 15s + jitter), ping every 25s with 10s timeout,
 * document.hidden pause, offline queue, boundary payload guards, and session_id enforcement.
 */
import type { ClientFrame, ConnectionState, ServerEvent, UserMessageFrame } from '../protocol/events';
import { resolveWsUrl } from '../protocol/api';
import { parseServerEvent } from '../protocol/guards';
import { useUi } from './ui';
import { useRuns } from './runs';

const BACKOFF_STEPS = [1000, 2000, 4000, 8000, 15000];
const PING_INTERVAL_MS = 25_000;
const PONG_TIMEOUT_MS = 10_000;
const MAX_OFFLINE_QUEUE = 10;

export class ConnectionManager {
  private ws: WebSocket | null = null;
  private retryCount = 0;
  private hasOpenedOnce = false;
  private urlOverride?: string;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private pingTimer: ReturnType<typeof setInterval> | null = null;
  private pongTimeoutTimer: ReturnType<typeof setTimeout> | null = null;
  private offlineQueue: UserMessageFrame[] = [];
  private onReconnectCallbacks: Array<() => void> = [];
  private eventListeners: Array<(event: ServerEvent) => void> = [];
  private isDestroyed = false;

  private readonly onVisibilityChange = () => this.handleVisibilityChange();

  constructor() {
    if (typeof document !== 'undefined') {
      document.addEventListener('visibilitychange', this.onVisibilityChange);
    }
  }

  public connect(urlOverride?: string) {
    if (this.isDestroyed) return;
    if (urlOverride !== undefined) {
      this.urlOverride = urlOverride;
    }

    if (this.reconnectTimer) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }

    if (this.ws && (this.ws.readyState === WebSocket.OPEN || this.ws.readyState === WebSocket.CONNECTING)) {
      return;
    }

    const state: ConnectionState = this.retryCount === 0 ? 'connecting' : 'reconnecting';
    useUi.getState().setConnection(state);

    const url = resolveWsUrl(this.urlOverride);

    try {
      this.ws = new WebSocket(url);
      this.ws.onopen = () => this.handleOpen();
      this.ws.onmessage = (event) => this.handleMessage(event);
      this.ws.onclose = () => this.handleClose();
      this.ws.onerror = () => this.handleError();
    } catch {
      this.handleClose();
    }
  }

  public reconnect(urlOverride?: string) {
    if (this.isDestroyed) return;
    this.retryCount = 0;
    this.hasOpenedOnce = true;
    this.disconnect();
    this.connect(urlOverride);
  }

  public disconnect() {
    this.cleanupTimers();
    if (this.ws) {
      this.ws.onopen = null;
      this.ws.onmessage = null;
      this.ws.onclose = null;
      this.ws.onerror = null;
      this.ws.close();
      this.ws = null;
    }
    useUi.getState().setConnection('offline');
  }

  public destroy() {
    this.isDestroyed = true;
    if (typeof document !== 'undefined') {
      document.removeEventListener('visibilitychange', this.onVisibilityChange);
    }
    this.disconnect();
    this.onReconnectCallbacks = [];
    this.eventListeners = [];
  }

  public sendFrame(frame: ClientFrame): boolean {
    // Spec Acceptance Criterion 1 & Rule R4: Every user_message frame MUST include session_id
    if (frame.type === 'user_message') {
      if (!frame.session_id || frame.session_id.trim() === '') {
        throw new Error('Violation of protocol: session_id is mandatory on all user_message frames.');
      }
    }

    if (!this.ws || this.ws.readyState !== WebSocket.OPEN) {
      if (frame.type === 'user_message') {
        if (this.offlineQueue.length >= MAX_OFFLINE_QUEUE) {
          return false;
        }
        this.offlineQueue.push(frame);
        return true;
      }
      return false;
    }

    this.ws.send(JSON.stringify(frame));
    return true;
  }

  public onReconnect(cb: () => void) {
    this.onReconnectCallbacks.push(cb);
    return () => {
      this.onReconnectCallbacks = this.onReconnectCallbacks.filter((c) => c !== cb);
    };
  }

  public addEventListener(listener: (event: ServerEvent) => void) {
    this.eventListeners.push(listener);
    return () => {
      this.eventListeners = this.eventListeners.filter((l) => l !== listener);
    };
  }

  private handleOpen() {
    const isReconnect = this.hasOpenedOnce || this.retryCount > 0;
    this.hasOpenedOnce = true;
    this.retryCount = 0;
    useUi.getState().setConnection('connected');
    this.startHeartbeat();

    // Flush queued offline messages
    while (this.offlineQueue.length > 0 && this.ws?.readyState === WebSocket.OPEN) {
      const queued = this.offlineQueue.shift();
      if (queued) this.sendFrame(queued);
    }

    if (isReconnect) {
      for (const cb of this.onReconnectCallbacks) {
        cb();
      }
    }
  }

  private handleMessage(evt: MessageEvent) {
    let raw: unknown;
    try {
      raw = JSON.parse(String(evt.data));
    } catch {
      return;
    }

    const parsed = parseServerEvent(raw);
    if (!parsed) return;

    if (parsed.type === 'pong') {
      if (this.pongTimeoutTimer) {
        clearTimeout(this.pongTimeoutTimer);
        this.pongTimeoutTimer = null;
      }
      return;
    }

    useRuns.getState().handleEvent(parsed);

    for (const listener of this.eventListeners) {
      listener(parsed);
    }
  }

  private handleClose() {
    this.cleanupTimers();
    this.ws = null;

    if (this.isDestroyed) return;

    if (typeof document !== 'undefined' && document.hidden) {
      useUi.getState().setConnection('offline');
      return;
    }

    this.scheduleReconnect();
  }

  private handleError() {
    // WebSocket errors trigger onclose automatically
  }

  private scheduleReconnect() {
    if (this.reconnectTimer) clearTimeout(this.reconnectTimer);

    useUi.getState().setConnection('reconnecting');

    const stepIndex = Math.min(this.retryCount, BACKOFF_STEPS.length - 1);
    const baseDelay = BACKOFF_STEPS[stepIndex] ?? 15000;
    const jitter = Math.random() * 600;
    const delay = Math.min(baseDelay + jitter, 15000);

    this.retryCount += 1;

    this.reconnectTimer = setTimeout(() => {
      this.connect();
    }, delay);
  }

  private startHeartbeat() {
    this.cleanupTimers();

    this.pingTimer = setInterval(() => {
      if (this.ws && this.ws.readyState === WebSocket.OPEN) {
        this.sendFrame({ type: 'ping' });

        if (this.pongTimeoutTimer) {
          clearTimeout(this.pongTimeoutTimer);
        }
        this.pongTimeoutTimer = setTimeout(() => {
          if (this.ws) {
            this.ws.close();
          }
        }, PONG_TIMEOUT_MS);
      }
    }, PING_INTERVAL_MS);
  }

  private cleanupTimers() {
    if (this.pingTimer) {
      clearInterval(this.pingTimer);
      this.pingTimer = null;
    }
    if (this.pongTimeoutTimer) {
      clearTimeout(this.pongTimeoutTimer);
      this.pongTimeoutTimer = null;
    }
    if (this.reconnectTimer) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
  }

  private handleVisibilityChange() {
    if (document.hidden) {
      if (this.reconnectTimer) {
        clearTimeout(this.reconnectTimer);
        this.reconnectTimer = null;
      }
    } else if (!this.ws || this.ws.readyState !== WebSocket.OPEN) {
      this.connect();
    }
  }
}

export const connection = new ConnectionManager();

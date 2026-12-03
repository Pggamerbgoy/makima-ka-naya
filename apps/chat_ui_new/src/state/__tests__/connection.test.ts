// @vitest-environment jsdom
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { ConnectionManager } from '../connection';
import type { UserMessageFrame } from '../../protocol/events';
import { parseServerEvent } from '../../protocol/guards';

describe('ConnectionManager & protocol guards', () => {
  let conn: ConnectionManager;

  beforeEach(() => {
    conn = new ConnectionManager();
  });

  afterEach(() => {
    conn.destroy();
    vi.unstubAllGlobals();
  });

  it('enforces session_id on all user_message frames (Acceptance Criterion 1)', () => {
    const invalidFrame = {
      type: 'user_message',
      task_id: 'task-123',
      message_id: 'msg-123',
      session_id: '',
      content: 'Hello',
      task: 'fast_chat',
      thinking_mode: 'auto',
    } as UserMessageFrame;

    expect(() => conn.sendFrame(invalidFrame)).toThrow(
      /Violation of protocol: session_id is mandatory/,
    );
  });

  it('accepts user_message frames with valid session_id', () => {
    const validFrame: UserMessageFrame = {
      type: 'user_message',
      task_id: 'task-123',
      message_id: 'msg-123',
      session_id: 'sess-valid-456',
      content: 'Hello',
      task: 'fast_chat',
      thinking_mode: 'auto',
    };

    expect(() => conn.sendFrame(validFrame)).not.toThrow();
  });

  it('validates server events strictly at the boundary with parseServerEvent', () => {
    expect(parseServerEvent(null)).toBeNull();
    expect(parseServerEvent({ type: 'unknown_future_evt' })).toBeNull();
    expect(parseServerEvent({ type: 'status', task_id: 't1' })).toBeNull();
    expect(parseServerEvent({ type: 'tool_call', id: 'c1' })).toBeNull();

    const parsed = parseServerEvent({
      type: 'tool_call',
      task_id: 't1',
      id: 'c1',
      name: 'read_file',
      arguments: { path: 'a.txt' },
    });
    expect(parsed?.type).toBe('tool_call');
  });

  it('preserves queued messages at the limit and rejects newer messages without dropping old ones', () => {
    const openedUrls: string[] = [];
    let socket: { readyState: number; onopen: (() => void) | null; sent: string[] } | undefined;
    class MockWebSocket {
      static CONNECTING = 0;
      static OPEN = 1;
      static CLOSED = 3;
      readyState = 0;
      onopen: (() => void) | null = null;
      onmessage: ((e: MessageEvent) => void) | null = null;
      onclose: (() => void) | null = null;
      onerror: (() => void) | null = null;
      sent: string[] = [];
      constructor(url: string) {
        openedUrls.push(url);
        socket = this;
      }
      send(data: string) {
        this.sent.push(data);
      }
      close() {
        this.readyState = 3;
      }
    }
    vi.stubGlobal('WebSocket', MockWebSocket);

    for (let i = 0; i < 10; i += 1) {
      expect(conn.sendFrame({
        type: 'user_message',
        task_id: `t-${i}`,
        message_id: `m-${i}`,
        session_id: 's-1',
        content: `Msg ${i}`,
        task: 'fast_chat',
        thinking_mode: 'auto',
      })).toBe(true);
    }
    expect(conn.sendFrame({
      type: 'user_message',
      task_id: 't-overflow',
      message_id: 'm-overflow',
      session_id: 's-1',
      content: 'Overflow',
      task: 'fast_chat',
      thinking_mode: 'auto',
    })).toBe(false);

    conn.connect('ws://127.0.0.1:9999/ws');
    expect(openedUrls[0]).toBe('ws://127.0.0.1:9999/ws');
    socket!.readyState = 1;
    socket!.onopen?.();
    expect(socket!.sent).toHaveLength(10);
    expect(socket!.sent.map((frame) => JSON.parse(frame).task_id)).toEqual(
      Array.from({ length: 10 }, (_, i) => `t-${i}`),
    );

    conn.disconnect();
    conn.connect();
    expect(openedUrls[1]).toBe('ws://127.0.0.1:9999/ws');
  });
});

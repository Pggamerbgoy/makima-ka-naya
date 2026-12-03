import { describe, expect, it } from 'vitest';
import { shouldAutoTitleSession, titleFromFirstMessage } from './chatHelpers';

describe('chat title helpers', () => {
  it('recognizes only blank generic sessions for automatic naming', () => {
    expect(shouldAutoTitleSession({ title: 'New session', message_count: 0 })).toBe(true);
    expect(shouldAutoTitleSession({ title: 'My title', message_count: 0 })).toBe(false);
    expect(shouldAutoTitleSession({ title: 'New chat', message_count: 2 })).toBe(false);
  });

  it('builds a compact title from the first message', () => {
    expect(titleFromFirstMessage('  Help   me\nwith this  ')).toBe('Help me with this');
    expect(titleFromFirstMessage('   ')).toBe('New chat');
    expect(titleFromFirstMessage('1234567890', 6)).toBe('12345…');
  });
});

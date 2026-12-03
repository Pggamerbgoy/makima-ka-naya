// @vitest-environment jsdom
import { describe, expect, it } from 'vitest';
import {
  MAX_ATTACHMENT_CHARS,
  MAX_ATTACHMENTS,
  readAttachmentFiles,
} from '../attachments';

describe('chat text attachments', () => {
  it('accepts text and code files and truncates over 120,000 chars', async () => {
    const bigContent = 'x'.repeat(MAX_ATTACHMENT_CHARS + 50);
    const bigFile = new File([bigContent], 'notes.md', { type: 'text/markdown' });
    const tsFile = new File(['export const ok = true;\n'], 'index.ts', { type: '' });

    const { accepted, rejected } = await readAttachmentFiles([bigFile, tsFile], 0);
    expect(rejected).toHaveLength(0);
    expect(accepted).toHaveLength(2);
    expect(accepted[0]?.truncated).toBe(true);
    expect(accepted[0]?.payload.text_preview?.length).toBe(MAX_ATTACHMENT_CHARS);
    expect(accepted[1]?.truncated).toBe(false);
    expect(accepted[1]?.payload.name).toBe('index.ts');
  });

  it('rejects binary files and enforces maximum attachment count', async () => {
    const imgFile = new File([new Uint8Array([137, 80, 78, 71])], 'photo.png', {
      type: 'image/png',
    });
    const nulFile = new File(['abc\u0000def'], 'sneaky.txt', { type: 'text/plain' });
    const valid1 = new File(['ok'], 'a.txt', { type: 'text/plain' });
    const valid2 = new File(['ok'], 'b.txt', { type: 'text/plain' });

    const res = await readAttachmentFiles([imgFile, nulFile, valid1, valid2], MAX_ATTACHMENTS - 1);
    expect(res.accepted).toHaveLength(1);
    expect(res.accepted[0]?.payload.name).toBe('a.txt');
    expect(res.rejected.some((r) => r.includes('photo.png'))).toBe(true);
    expect(res.rejected.some((r) => r.includes('sneaky.txt'))).toBe(true);
    expect(res.rejected.some((r) => r.includes('b.txt'))).toBe(true);
  });
});

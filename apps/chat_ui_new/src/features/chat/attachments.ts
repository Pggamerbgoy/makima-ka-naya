/**
 * Text attachment validation and bounded reader for Composer.
 * Spec: UI_SPEC.md 5.2, 7 (max 5 attachments, text-only previews up to 120,000 chars each).
 */
import type { AttachmentPayload } from '../../protocol/events';
import { newId } from '../../lib/id';

export const MAX_ATTACHMENTS = 5;
export const MAX_ATTACHMENT_CHARS = 120_000;

export interface StagedAttachment {
  payload: AttachmentPayload;
  truncated: boolean;
}

const TEXT_EXTENSIONS = new Set([
  'txt', 'md', 'markdown', 'csv', 'tsv', 'json', 'jsonl', 'yaml', 'yml', 'toml',
  'xml', 'html', 'htm', 'css', 'scss', 'js', 'jsx', 'mjs', 'cjs', 'ts', 'tsx',
  'py', 'rs', 'go', 'java', 'c', 'h', 'cpp', 'hpp', 'cs', 'rb', 'php', 'sh',
  'bash', 'zsh', 'ps1', 'sql', 'env', 'ini', 'conf', 'log', 'diff', 'patch', 'svg',
]);

const TEXT_MIME_EXACT = new Set([
  'application/json',
  'application/ld+json',
  'application/javascript',
  'application/typescript',
  'application/xml',
  'application/x-yaml',
  'application/yaml',
  'application/toml',
  'application/x-sh',
  'image/svg+xml',
]);

export function isTextLikeFile(file: File): boolean {
  const mime = (file.type || '').toLowerCase();
  if (mime.startsWith('text/') || TEXT_MIME_EXACT.has(mime)) {
    return true;
  }
  const name = file.name.toLowerCase();
  const dotIdx = name.lastIndexOf('.');
  if (dotIdx > -1) {
    const ext = name.slice(dotIdx + 1);
    if (TEXT_EXTENSIONS.has(ext)) return true;
  }
  return false;
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export async function readAttachmentFiles(
  files: FileList | File[],
  existingCount: number,
): Promise<{ accepted: StagedAttachment[]; rejected: string[] }> {
  const accepted: StagedAttachment[] = [];
  const rejected: string[] = [];
  const fileArray = Array.from(files);

  for (const file of fileArray) {
    if (existingCount + accepted.length >= MAX_ATTACHMENTS) {
      rejected.push(`Maximum ${MAX_ATTACHMENTS} attachments allowed ("${file.name}" skipped).`);
      continue;
    }

    if (!isTextLikeFile(file)) {
      rejected.push(`Unsupported binary file "${file.name}" (only text/code files are supported).`);
      continue;
    }

    try {
      const rawText = await file.text();
      if (rawText.includes('\u0000')) {
        rejected.push(`Binary content detected in "${file.name}" (skipped).`);
        continue;
      }

      const truncated = rawText.length > MAX_ATTACHMENT_CHARS;
      const preview = truncated ? rawText.slice(0, MAX_ATTACHMENT_CHARS) : rawText;

      accepted.push({
        truncated,
        payload: {
          id: newId(),
          name: file.name,
          mime_type: file.type || 'text/plain',
          size: file.size,
          text_preview: preview,
        },
      });
    } catch {
      rejected.push(`Could not read "${file.name}".`);
    }
  }

  return { accepted, rejected };
}

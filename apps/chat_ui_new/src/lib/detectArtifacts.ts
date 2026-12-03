import type { Artifact, ArtifactKind } from '../protocol/types';

interface DetectOptions {
  messageId?: string;
  sessionId?: string;
}

const MEDIA_EXT_MAP: Record<string, ArtifactKind> = {
  pdf: 'pdf',
  mp4: 'video',
  webm: 'video',
  mp3: 'audio',
  wav: 'audio',
  ogg: 'audio',
  aac: 'audio',
  png: 'image',
  jpg: 'image',
  jpeg: 'image',
  gif: 'image',
  webp: 'image',
  svg: 'image',
};

function getKindFromUrl(url: string): ArtifactKind {
  const withoutQuery = url.split('?')[0] ?? '';
  const clean = (withoutQuery.split('#')[0] ?? '').toLowerCase();
  const parts = clean.split('.');
  const ext = parts.length > 1 ? parts[parts.length - 1] ?? '' : '';
  return MEDIA_EXT_MAP[ext] || 'image';
}

export function detectArtifacts(content: string, options?: DetectOptions): Artifact[] {
  if (!content || typeof content !== 'string' || !content.trim()) {
    return [];
  }

  const msgPrefix = options?.messageId ? `${options.messageId}-` : '';
  const artifacts: Artifact[] = [];
  let counter = 0;

  // 1. Code fences
  const codeFenceRegex = /```([a-zA-Z0-9_-]+)?\r?\n([\s\S]*?)```/g;
  let fenceMatch: RegExpExecArray | null;

  while ((fenceMatch = codeFenceRegex.exec(content)) !== null) {
    const rawLang = (fenceMatch[1] || '').trim().toLowerCase();
    const body = (fenceMatch[2] || '').trim();
    if (!body) continue;

    counter += 1;
    let kind: ArtifactKind = 'code';
    let title = `Code (${rawLang || 'snippet'})`;

    if (rawLang === 'mermaid') {
      kind = 'diagram';
      title = 'Mermaid Diagram';
    } else if (rawLang === 'html') {
      kind = 'html';
      title = 'HTML Preview';
    } else if (rawLang === 'diff') {
      kind = 'diff';
      title = 'Diff';
    } else if (rawLang === 'json') {
      kind = 'json';
      title = 'JSON Data';
    } else if (rawLang === 'csv') {
      kind = 'table';
      title = 'CSV Table';
    }

    artifacts.push({
      id: `detected-${msgPrefix}${kind}-${counter}`,
      kind,
      title,
      language: rawLang || undefined,
      content: body,
      downloadable: true,
      metadata: {
        fromContent: true,
        messageId: options?.messageId,
        sessionId: options?.sessionId,
      },
    });
  }

  // 2. Standalone Markdown tables outside code fences
  const textWithoutCodeFences = content.replace(/```[\s\S]*?```/g, '');
  // Match lines with markdown tables (with optional leading/trailing indentation)
  const tableRegex = /(?:^|\n)([ \t]*\|[^\n]+\|[ \t]*\r?\n[ \t]*\|(?:\s*:?-+:?\s*\|)+[ \t]*(?:\r?\n[ \t]*\|[^\n]+\|[ \t]*)+)/g;
  let tableMatch: RegExpExecArray | null;

  while ((tableMatch = tableRegex.exec(textWithoutCodeFences)) !== null) {
    const tableBody = (tableMatch[1] || '').trim();
    if (tableBody) {
      counter += 1;
      artifacts.push({
        id: `detected-${msgPrefix}table-${counter}`,
        kind: 'table',
        title: 'Markdown Table',
        content: tableBody,
        downloadable: true,
        metadata: {
          fromContent: true,
          messageId: options?.messageId,
          sessionId: options?.sessionId,
        },
      });
    }
  }

  // 3. Image / Media links: ![alt](url)
  const imageRegex = /!\[([^\]]*)\]\(([^)]+)\)/g;
  let imgMatch: RegExpExecArray | null;

  while ((imgMatch = imageRegex.exec(textWithoutCodeFences)) !== null) {
    const alt = (imgMatch[1] || '').trim();
    const url = (imgMatch[2] || '').trim();
    if (url) {
      counter += 1;
      const kind = getKindFromUrl(url);
      artifacts.push({
        id: `detected-${msgPrefix}media-${counter}`,
        kind,
        title: alt || `${kind.toUpperCase()} Link`,
        url,
        downloadable: !url.startsWith('data:'),
        metadata: {
          fromContent: true,
          alt,
          messageId: options?.messageId,
          sessionId: options?.sessionId,
        },
      });
    }
  }

  // 4. Standalone PDF links in text (e.g. [Document](url.pdf) or plain url ending with .pdf)
  const pdfLinkRegex = /(?:\[([^\]]+)\]\(([^)]+\.pdf(?:\?[^)]*)?)\)|(?<!\()https?:\/\/[^\s)]+\.pdf(?:\?[^\s)]*)?)/gi;
  let pdfMatch: RegExpExecArray | null;

  while ((pdfMatch = pdfLinkRegex.exec(textWithoutCodeFences)) !== null) {
    const linkTitle = pdfMatch[1]?.trim();
    const rawUrl = pdfMatch[2] || pdfMatch[0] || '';
    const pdfUrl = rawUrl.trim();
    // Avoid duplicate if already picked up by image markdown
    if (pdfUrl && !artifacts.some((a) => a.url === pdfUrl)) {
      counter += 1;
      artifacts.push({
        id: `detected-${msgPrefix}pdf-${counter}`,
        kind: 'pdf',
        title: linkTitle || 'PDF Document',
        url: pdfUrl,
        downloadable: true,
        metadata: {
          fromContent: true,
          messageId: options?.messageId,
          sessionId: options?.sessionId,
        },
      });
    }
  }

  return artifacts;
}

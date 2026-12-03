/**
 * Pure helper utilities for ArtifactView and LibraryView (download extension mapping, copy payload).
 */
import type { Artifact, ArtifactKind } from '../../protocol/types';

export function getArtifactTextPayload(art: Artifact): string {
  return art.content || (art.data !== undefined ? JSON.stringify(art.data, null, 2) : art.url || '');
}

const KIND_EXTENSIONS: Partial<Record<ArtifactKind, string>> = {
  html: 'html',
  json: 'json',
  markdown: 'md',
  document: 'md',
  diff: 'diff',
  log: 'log',
  diagram: 'mmd',
  table: 'csv',
  chart: 'json',
};

export function getArtifactExtension(art: Artifact): string {
  if (art.kind === 'code' && art.language) {
    const clean = art.language.toLowerCase().replace(/[^a-z0-9]+/g, '');
    if (clean === 'typescript') return 'ts';
    if (clean === 'javascript') return 'js';
    if (clean === 'python') return 'py';
    if (clean) return clean;
  }
  return KIND_EXTENSIONS[art.kind] || 'txt';
}

export function triggerArtifactDownload(art: Artifact) {
  const safeBase = (art.title || 'artifact').toLowerCase().replace(/[^a-z0-9]+/g, '-') || 'artifact';

  if (art.url && !art.content) {
    const a = document.createElement('a');
    a.href = art.url;
    a.download = safeBase;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    return;
  }

  const payload =
    art.content || (art.data !== undefined ? JSON.stringify(art.data, null, 2) : '');
  const blob = new Blob([payload], { type: art.mime_type || 'text/plain;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = `${safeBase}.${getArtifactExtension(art)}`;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

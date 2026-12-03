export function readDraftStorage(sessionId: string): string {
  try {
    return localStorage.getItem(`nx:draft:${sessionId}`) || '';
  } catch {
    return '';
  }
}

export function writeDraftStorage(sessionId: string | null, value: string): void {
  if (!sessionId) return;
  try {
    localStorage.setItem(`nx:draft:${sessionId}`, value);
  } catch {
    /* Storage unavailable */
  }
}

export function clearDraftStorage(sessionId: string | null): void {
  if (!sessionId) return;
  try {
    localStorage.removeItem(`nx:draft:${sessionId}`);
  } catch {
    /* Storage unavailable */
  }
}

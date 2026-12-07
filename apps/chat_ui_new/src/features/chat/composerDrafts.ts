const DRAFT_KEY_PREFIX = 'nx:draft:';

export function readDraftStorage(sessionId: string, persist = true): string {
  if (!persist) return '';
  try {
    return localStorage.getItem(`${DRAFT_KEY_PREFIX}${sessionId}`) || '';
  } catch {
    return '';
  }
}

export function writeDraftStorage(sessionId: string | null, value: string, persist = true): void {
  if (!sessionId) return;
  if (!persist) {
    clearDraftStorage(sessionId);
    return;
  }
  try {
    localStorage.setItem(`${DRAFT_KEY_PREFIX}${sessionId}`, value);
  } catch {
    /* Storage unavailable */
  }
}

export function clearDraftStorage(sessionId: string | null): void {
  if (!sessionId) return;
  try {
    localStorage.removeItem(`${DRAFT_KEY_PREFIX}${sessionId}`);
  } catch {
    /* Storage unavailable */
  }
}

export function purgeAllDraftStorage(): void {
  try {
    const keysToRemove: string[] = [];
    for (let i = 0; i < localStorage.length; i++) {
      const key = localStorage.key(i);
      if (key && key.startsWith(DRAFT_KEY_PREFIX)) {
        keysToRemove.push(key);
      }
    }
    for (const key of keysToRemove) {
      localStorage.removeItem(key);
    }
  } catch {
    /* Storage unavailable */
  }
}

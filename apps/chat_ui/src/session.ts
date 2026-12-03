import type { UiSettings } from './types';

export const SESSION_VERSION = 1;
export const MAX_SESSION_BYTES = 2_000_000;
const SETTINGS_KEY = 'makima.settings';
const MESSAGES_KEY = 'makima.messages';

export type PersistedSession<TMessage> = {
  version: number;
  settings?: Partial<UiSettings>;
  messages?: TMessage[];
};

function parse<T>(value: string | null): T | undefined {
  if (!value) return undefined;
  try { return JSON.parse(value) as T; } catch { return undefined; }
}

export function loadSession<TMessage extends { pending?: boolean; content?: string }>(): { settings?: Partial<UiSettings>; messages: TMessage[] } {
  const envelope = parse<PersistedSession<TMessage>>(localStorage.getItem('makima.session'));
  const rawMessages: TMessage[] = (envelope?.version === SESSION_VERSION
    ? envelope.messages
    : parse<TMessage[]>(localStorage.getItem(MESSAGES_KEY))) ?? [];

  // Sanitize: messages loaded from cold storage must never be stuck in a pending generating state.
  // Empty pending placeholders from interrupted turns are filtered out; messages with content have pending cleared.
  const sanitizedMessages = rawMessages
    .filter((m) => !(m.pending && !m.content))
    .map((m) => (m.pending ? { ...m, pending: false } : m));

  const settings = envelope?.version === SESSION_VERSION
    ? envelope.settings
    : parse<Partial<UiSettings>>(localStorage.getItem(SETTINGS_KEY));

  return { settings, messages: sanitizedMessages };
}

export function saveSession<TMessage extends { pending?: boolean; content?: string }>(settings: UiSettings, messages: TMessage[]): void {
  // Never persist temporary pending: true state or empty in-flight stubs to localStorage
  const persistable = messages
    .filter((m) => !(m.pending && !m.content))
    .map((m) => (m.pending ? { ...m, pending: false } : m));

  const payload: PersistedSession<TMessage> = { version: SESSION_VERSION, settings, messages: persistable };
  const encoded = JSON.stringify(payload);
  if (encoded.length > MAX_SESSION_BYTES) {
    const trimmed = { ...payload, messages: persistable.slice(-20) };
    localStorage.setItem('makima.session', JSON.stringify(trimmed));
    return;
  }
  localStorage.setItem('makima.session', encoded);
}

export function clearSession(): void {
  localStorage.removeItem('makima.session');
  localStorage.removeItem(SETTINGS_KEY);
  localStorage.removeItem(MESSAGES_KEY);
}

/**
 * Intelligently generates a concise, human-readable session title from the user prompt,
 * matching the behavior of ChatGPT and Gemini.
 */
export function generateChatTitle(prompt: string): string {
  if (!prompt || !prompt.trim()) {
    return 'New conversation';
  }

  // 1. Extract first meaningful line
  const lines = prompt.trim().split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
  let text = lines[0] || '';

  // 2. Strip leading code block markers, quotes, and markdown tokens
  text = text.replace(/^[`"'#*>-]+/, '').trim();

  // 3. Detect and extract strong action verb if present
  let actionPrefix = '';
  const actionMatch = /^(inspect|audit|check|debug|fix|analyze|review|explain|summarize|compare)\b/i.exec(text);
  if (actionMatch) {
    actionPrefix = actionMatch[1].charAt(0).toUpperCase() + actionMatch[1].slice(1).toLowerCase();
  }

  // 4. Strip conversational boilerplate / polite prefixes iteratively
  const prefixes = [
    /^please\s+/i,
    /^(?:can|could|would)\s+you\s+(?:please\s+)?(?:help\s+me\s+)?(?:to\s+)?/i,
    /^(?:i\s+need|i\s+want|i'd\s+like)\s+(?:you\s+to\s+|to\s+)?/i,
    /^how\s+(?:to|do\s+i|can\s+i)\s+/i,
    /^(?:write|create|build|generate|make)\s+(?:me\s+)?(?:a|an)?\s+/i,
    /^(?:explain|summarize|describe|tell\s+me\s+about|what\s+is|what\s+are)\s+(?:to\s+me\s+)?/i,
    /^(?:inspect|audit|check|debug|fix|analyze|review)\s+/i,
    /^show\s+(?:me\s+)?/i,
  ];

  let iterations = 0;
  let changed = true;
  while (changed && iterations < 5) {
    changed = false;
    iterations++;
    for (const rx of prefixes) {
      const before = text;
      text = text.replace(rx, '').trim();
      if (text.length < before.length) {
        changed = true;
      }
    }
  }

  // If text became too short after stripping, fall back to cleaned initial line
  if (text.length < 3) {
    text = lines[0].replace(/^[`"'#*>-]+/, '').trim();
  }

  // Clean trailing punctuation
  text = text.replace(/[\?.,:;!]+$/, '').trim();

  // Check for common short greetings
  if (/^(hi|hello|hey|yo|good morning|good evening|test)\b/i.test(text) && text.length < 15) {
    return 'Quick inquiry';
  }

  // Known technical acronyms to preserve in exact uppercase
  const acronyms = new Set([
    'AI', 'API', 'UI', 'UX', 'LLM', 'JSON', 'CSS', 'HTML', 'SVG',
    'SQL', 'REST', 'WASM', 'MCP', 'KV', 'RAM', 'CPU', 'CLI', 'SDK',
    'HTTP', 'HTTPS', 'FFI', 'OS', 'ID', 'UUID', 'DB', 'PR', 'CI', 'CD',
  ]);

  const words = text.split(/\s+/).filter(Boolean);
  if (!words.length) return 'New conversation';

  const maxWords = 6;
  const selectedWords = words.slice(0, maxWords);

  // Remove trailing prepositions from selected words
  while (
    selectedWords.length > 2 &&
    /^(and|or|for|to|in|of|on|at|by|with|a|an|the)$/i.test(selectedWords[selectedWords.length - 1])
  ) {
    selectedWords.pop();
  }

  const titleCased = selectedWords.map((word, idx) => {
    const clean = word.replace(/[^a-zA-Z0-9_-]/g, '');
    const upper = clean.toUpperCase();
    if (acronyms.has(upper)) {
      return word.replace(clean, upper);
    }
    if (idx === 0 || !/^(and|or|for|to|in|of|on|at|by|with|a|an|the)$/i.test(word)) {
      return word.charAt(0).toUpperCase() + word.slice(1);
    }
    return word.toLowerCase();
  }).join(' ');

  let result = actionPrefix && !titleCased.toLowerCase().startsWith(actionPrefix.toLowerCase())
    ? `${actionPrefix} ${titleCased}`
    : titleCased;

  // Trim to max ~42 characters at word boundary
  if (result.length > 42) {
    result = result.slice(0, 40).trim();
    const lastSpace = result.lastIndexOf(' ');
    if (lastSpace > 18) {
      result = result.slice(0, lastSpace);
    }
  }

  return result || 'New conversation';
}

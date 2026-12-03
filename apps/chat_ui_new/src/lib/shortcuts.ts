import { useEffect, useRef } from 'react';

export interface ShortcutHandlers {
  onSearchThreads?: () => void;
  onNewChat?: () => void;
  onFocusComposer?: () => void;
  onCancelTask?: () => void;
  onToggleThreads?: () => void;
  onToggleInspector?: () => void;
  onOpenHelp?: () => void;
  onEscape?: () => void;
}

export function isInputElement(el: EventTarget | null): boolean {
  if (!el || !(el instanceof HTMLElement)) return false;
  const tag = el.tagName.toLowerCase();
  return (
    tag === 'input' ||
    tag === 'textarea' ||
    tag === 'select' ||
    el.isContentEditable ||
    el.getAttribute('contenteditable') === 'true'
  );
}

export function handleKeyboardShortcut(e: KeyboardEvent, handlers: ShortcutHandlers): boolean {
  const isInput = isInputElement(e.target);
  const isMac = typeof navigator !== 'undefined' && /Mac|iPod|iPhone|iPad/.test(navigator.platform);
  const mod = isMac ? e.metaKey : e.ctrlKey;

  // 1. Escape works everywhere, including inputs (AC 7)
  if (e.key === 'Escape') {
    if (handlers.onEscape) {
      handlers.onEscape();
      return true;
    }
    return false;
  }

  // 2. Composer focus shortcut (Ctrl/Cmd+/) works everywhere (AC 7)
  if (mod && (e.key === '/' || e.code === 'Slash')) {
    e.preventDefault();
    handlers.onFocusComposer?.();
    return true;
  }

  // If typing in an input or textarea, block all other global shortcuts (AC 7)
  if (isInput) {
    return false;
  }

  // 3. Question mark '?' opens shortcut help dialog
  if (e.key === '?' && !mod && !e.altKey) {
    e.preventDefault();
    handlers.onOpenHelp?.();
    return true;
  }

  // 4. Ctrl/Cmd+K search threads
  if (mod && (e.key === 'k' || e.key === 'K')) {
    e.preventDefault();
    handlers.onSearchThreads?.();
    return true;
  }

  // 5. Ctrl/Cmd+Shift+O new chat
  if (mod && e.shiftKey && (e.key === 'o' || e.key === 'O')) {
    e.preventDefault();
    handlers.onNewChat?.();
    return true;
  }

  // 6. Ctrl/Cmd+B toggle threads drawer
  if (mod && !e.shiftKey && (e.key === 'b' || e.key === 'B')) {
    e.preventDefault();
    handlers.onToggleThreads?.();
    return true;
  }

  // 7. Ctrl/Cmd+I toggle inspector panel
  if (mod && !e.shiftKey && (e.key === 'i' || e.key === 'I')) {
    e.preventDefault();
    handlers.onToggleInspector?.();
    return true;
  }

  // 8. Ctrl/Cmd+. cancel running task
  if (mod && (e.key === '.' || e.code === 'Period')) {
    e.preventDefault();
    handlers.onCancelTask?.();
    return true;
  }

  return false;
}

export function useShortcuts(handlers: ShortcutHandlers) {
  const handlersRef = useRef(handlers);
  handlersRef.current = handlers;

  useEffect(() => {
    const listener = (e: KeyboardEvent) => {
      handleKeyboardShortcut(e, handlersRef.current);
    };
    window.addEventListener('keydown', listener);
    return () => {
      window.removeEventListener('keydown', listener);
    };
  }, []);
}

// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest';
import { handleKeyboardShortcut, type ShortcutHandlers } from '../shortcuts';

describe('shortcuts engine', () => {
  it('triggers onSearchThreads on Ctrl/Cmd+K when not typing in input', () => {
    const handlers: ShortcutHandlers = { onSearchThreads: vi.fn() };
    const event = new KeyboardEvent('keydown', { key: 'k', ctrlKey: true });
    const handled = handleKeyboardShortcut(event, handlers);

    expect(handled).toBe(true);
    expect(handlers.onSearchThreads).toHaveBeenCalledTimes(1);
  });

  it('triggers onNewChat on Ctrl/Cmd+Shift+O', () => {
    const handlers: ShortcutHandlers = { onNewChat: vi.fn() };
    const event = new KeyboardEvent('keydown', { key: 'o', ctrlKey: true, shiftKey: true });
    const handled = handleKeyboardShortcut(event, handlers);

    expect(handled).toBe(true);
    expect(handlers.onNewChat).toHaveBeenCalledTimes(1);
  });

  it('triggers onOpenHelp on ? key', () => {
    const handlers: ShortcutHandlers = { onOpenHelp: vi.fn() };
    const event = new KeyboardEvent('keydown', { key: '?' });
    const handled = handleKeyboardShortcut(event, handlers);

    expect(handled).toBe(true);
    expect(handlers.onOpenHelp).toHaveBeenCalledTimes(1);
  });

  it('blocks regular shortcuts when event target is an input or textarea (AC 7)', () => {
    const handlers: ShortcutHandlers = {
      onSearchThreads: vi.fn(),
      onOpenHelp: vi.fn(),
      onToggleThreads: vi.fn(),
    };

    const input = document.createElement('input');
    const inputEvent = new KeyboardEvent('keydown', { key: 'k', ctrlKey: true });
    Object.defineProperty(inputEvent, 'target', { value: input, enumerable: true });

    const handled = handleKeyboardShortcut(inputEvent, handlers);
    expect(handled).toBe(false);
    expect(handlers.onSearchThreads).not.toHaveBeenCalled();

    const questionEvent = new KeyboardEvent('keydown', { key: '?' });
    Object.defineProperty(questionEvent, 'target', { value: input, enumerable: true });
    expect(handleKeyboardShortcut(questionEvent, handlers)).toBe(false);
    expect(handlers.onOpenHelp).not.toHaveBeenCalled();
  });

  it('permits Escape and Composer focus shortcut even while focused inside an input (AC 7)', () => {
    const handlers: ShortcutHandlers = {
      onEscape: vi.fn(),
      onFocusComposer: vi.fn(),
    };

    const textarea = document.createElement('textarea');

    // 1. Escape
    const escEvent = new KeyboardEvent('keydown', { key: 'Escape' });
    Object.defineProperty(escEvent, 'target', { value: textarea, enumerable: true });
    const escHandled = handleKeyboardShortcut(escEvent, handlers);
    expect(escHandled).toBe(true);
    expect(handlers.onEscape).toHaveBeenCalledTimes(1);

    // 2. Ctrl/Cmd+/
    const slashEvent = new KeyboardEvent('keydown', { key: '/', ctrlKey: true });
    Object.defineProperty(slashEvent, 'target', { value: textarea, enumerable: true });
    const slashHandled = handleKeyboardShortcut(slashEvent, handlers);
    expect(slashHandled).toBe(true);
    expect(handlers.onFocusComposer).toHaveBeenCalledTimes(1);
  });

  it('triggers onToggleThreads on Ctrl+B and onToggleInspector on Ctrl+I', () => {
    const handlers: ShortcutHandlers = {
      onToggleThreads: vi.fn(),
      onToggleInspector: vi.fn(),
    };

    const bEvent = new KeyboardEvent('keydown', { key: 'b', ctrlKey: true });
    expect(handleKeyboardShortcut(bEvent, handlers)).toBe(true);
    expect(handlers.onToggleThreads).toHaveBeenCalledTimes(1);

    const iEvent = new KeyboardEvent('keydown', { key: 'i', ctrlKey: true });
    expect(handleKeyboardShortcut(iEvent, handlers)).toBe(true);
    expect(handlers.onToggleInspector).toHaveBeenCalledTimes(1);
  });
});

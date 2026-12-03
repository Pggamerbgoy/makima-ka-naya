/**
 * Toast store and notification dispatch helpers.
 * Spec: UI_SPEC.md 4.5. Max 3 visible, errors persist, auto-dismiss 5s for non-errors.
 */
import { create } from 'zustand';
import { newId } from '../lib/id';

export type ToastVariant = 'default' | 'ok' | 'warn' | 'error';

export interface Toast {
  id: string;
  message: string;
  variant: ToastVariant;
  persistent?: boolean;
}

interface ToastStore {
  toasts: Toast[];
  add: (message: string, variant?: ToastVariant, persistent?: boolean) => void;
  remove: (id: string) => void;
  clear: () => void;
}

export const useToastStore = create<ToastStore>((set) => ({
  toasts: [],
  add: (message, variant = 'default', persistent) => {
    const id = newId();
    const isError = variant === 'error';
    const shouldPersist = persistent ?? isError;

    set((s) => {
      // Keep at most 2 previous so the new one makes 3 max
      const current = s.toasts.slice(-2);
      return {
        toasts: [...current, { id, message, variant, persistent: shouldPersist }],
      };
    });

    if (!shouldPersist) {
      setTimeout(() => {
        set((s) => ({ toasts: s.toasts.filter((t) => t.id !== id) }));
      }, 5000);
    }
  },
  remove: (id) => set((s) => ({ toasts: s.toasts.filter((t) => t.id !== id) })),
  clear: () => set({ toasts: [] }),
}));

export const toast = {
  show: (message: string) => useToastStore.getState().add(message, 'default'),
  ok: (message: string) => useToastStore.getState().add(message, 'ok'),
  success: (message: string) => useToastStore.getState().add(message, 'ok'),
  warn: (message: string) => useToastStore.getState().add(message, 'warn'),
  error: (message: string) => useToastStore.getState().add(message, 'error', true),
};

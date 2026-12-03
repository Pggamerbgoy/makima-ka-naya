import { lazy, Suspense, useEffect, useState } from 'react';
import clsx from 'clsx';
import { ErrorBoundary } from './components/ErrorBoundary';
import { ShortcutHelpDialog } from './components/ShortcutHelpDialog';
import { Toaster } from './components/Toaster';
import { TopBar } from './components/TopBar';
import { ChatView } from './features/chat/ChatView';
import { InspectorPanel } from './features/inspector/InspectorPanel';
import { LibraryView } from './features/library/LibraryView';
import { ThreadList } from './features/threads/ThreadList';
import { useShortcuts } from './lib/shortcuts';
import { useRuns } from './state/runs';
import { useSessions } from './state/sessions';
import { useSettings } from './state/settings';
import { useUi } from './state/ui';

// Lazy-loaded views to keep initial bundle lean (UI_SPEC.md 10)
const SettingsView = lazy(() =>
  import('./features/settings/SettingsView').then((m) => ({ default: m.SettingsView })),
);
const SystemView = lazy(() =>
  import('./features/system/SystemView').then((m) => ({ default: m.SystemView })),
);
const ExtensionsView = lazy(() =>
  import('./features/extensions/ExtensionsView').then((m) => ({ default: m.ExtensionsView })),
);
// DevGallery excluded from production builds per Phase 7 AC 5
const DevGallery = import.meta.env.DEV
  ? lazy(() => import('./features/dev/Gallery').then((m) => ({ default: m.Gallery })))
  : () => null;

function Main() {
  const view = useUi((s) => s.view);
  switch (view) {
    case 'library':
      return <LibraryView />;
    case 'system':
      return (
        <Suspense fallback={<div className="p-8 text-xs text-ink-dim">Loading system view...</div>}>
          <SystemView />
        </Suspense>
      );
    case 'extensions':
      return (
        <Suspense fallback={<div className="p-8 text-xs text-ink-dim">Loading extensions...</div>}>
          <ExtensionsView />
        </Suspense>
      );
    case 'settings':
      return (
        <Suspense fallback={<div className="p-8 text-xs text-ink-dim">Loading settings...</div>}>
          <SettingsView />
        </Suspense>
      );
    default:
      return <ChatView />;
  }
}

export function App() {
  const { threadsOpen, inspectorOpen, toggleThreads, toggleInspector, setView } = useUi();
  const { createSession } = useSessions();
  const { cancelActiveTask } = useRuns();

  const [shortcutHelpOpen, setShortcutHelpOpen] = useState(false);

  useEffect(() => {
    useSettings.getState().loadSettings();
  }, []);

  useEffect(() => {
    const keepNarrowLayoutExclusive = () => {
      if (window.matchMedia('(max-width: 1279px)').matches) {
        useUi.setState((state) =>
          state.threadsOpen && state.inspectorOpen ? { inspectorOpen: false } : state,
        );
      }
    };

    window.addEventListener('resize', keepNarrowLayoutExclusive);
    keepNarrowLayoutExclusive();
    return () => window.removeEventListener('resize', keepNarrowLayoutExclusive);
  }, []);

  // Global keyboard shortcuts (UI_SPEC.md 5.1, 5.2)
  useShortcuts({
    onSearchThreads: () => {
      if (!useUi.getState().threadsOpen) {
        toggleThreads();
      }
      window.requestAnimationFrame(() => {
        const searchInput = document.querySelector<HTMLInputElement>('#thread-search');
        searchInput?.focus();
        searchInput?.select();
      });
    },
    onNewChat: async () => {
      setView('chat');
      await createSession();
      window.requestAnimationFrame(() => {
        document.querySelector<HTMLTextAreaElement>('#chat-composer')?.focus();
      });
    },
    onFocusComposer: () => {
      setView('chat');
      window.requestAnimationFrame(() => {
        document.querySelector<HTMLTextAreaElement>('#chat-composer')?.focus();
      });
    },
    onCancelTask: () => {
      cancelActiveTask();
    },
    onToggleThreads: () => {
      toggleThreads();
    },
    onToggleInspector: () => {
      toggleInspector();
    },
    onOpenHelp: () => {
      setShortcutHelpOpen(true);
    },
    onEscape: () => {
      setShortcutHelpOpen(false);
      if (typeof window !== 'undefined' && window.innerWidth < 1280) {
        const current = useUi.getState();
        if (current.threadsOpen) toggleThreads();
        if (current.inspectorOpen) toggleInspector();
      }
    },
  });

  const isDev =
    import.meta.env.DEV &&
    typeof window !== 'undefined' &&
    new URLSearchParams(window.location.search).has('dev');

  if (isDev) {
    return (
      <ErrorBoundary>
        <Suspense fallback={<div className="p-8 text-sm text-ink">Loading gallery...</div>}>
          <DevGallery />
        </Suspense>
      </ErrorBoundary>
    );
  }

  return (
    <div className="shell">
      <div className="shell__top">
        <TopBar />
      </div>

      <aside
        className={clsx('shell__threads border-r border-line bg-panel', !threadsOpen && 'hidden')}
        aria-label="Conversations"
      >
        <ErrorBoundary>
          <ThreadList />
        </ErrorBoundary>
      </aside>

      <main className="shell__main bg-canvas">
        <ErrorBoundary>
          <Main />
        </ErrorBoundary>
      </main>

      <aside
        className={clsx('shell__inspector border-l border-line bg-panel', !inspectorOpen && 'hidden')}
        aria-label="Inspector"
      >
        <ErrorBoundary>
          <InspectorPanel />
        </ErrorBoundary>
      </aside>

      {/* Scrim for drawer mode (< 1280px). Hidden on wide screens via CSS utility. */}
      {(threadsOpen || inspectorOpen) && (
        <button
          type="button"
          aria-label="Close panels"
          className="fixed inset-0 top-[var(--topbar-h)] z-20 bg-canvas/75 backdrop-blur-sm min-[1280px]:hidden"
          onClick={() => {
            if (threadsOpen) toggleThreads();
            if (inspectorOpen) toggleInspector();
          }}
        />
      )}

      {/* Global toast notification live region */}
      <Toaster />

      {/* Keyboard shortcuts help dialog */}
      <ShortcutHelpDialog open={shortcutHelpOpen} onClose={() => setShortcutHelpOpen(false)} />
    </div>
  );
}

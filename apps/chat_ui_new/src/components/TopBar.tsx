import clsx from 'clsx';
import { Boxes, Library, MessageSquare, Moon, PanelLeft, PanelRight, Settings, Sun, Activity, type LucideIcon } from 'lucide-react';
import { VoiceControls } from '../features/chat/VoiceControls';
import { useUi, type View } from '../state/ui';

const NAV: Array<{ view: View; label: string; Icon: LucideIcon }> = [
  { view: 'chat', label: 'Chat', Icon: MessageSquare },
  { view: 'library', label: 'Library', Icon: Library },
  { view: 'system', label: 'System', Icon: Activity },
  { view: 'extensions', label: 'Extensions', Icon: Boxes },
  { view: 'settings', label: 'Settings', Icon: Settings },
];

const iconBtn =
  'inline-flex h-11 w-11 items-center justify-center rounded-md text-ink-dim hover:bg-raised hover:text-ink';

export function TopBar() {
  const {
    view,
    setView,
    theme,
    toggleTheme,
    toggleThreads,
    toggleInspector,
    threadsOpen,
    inspectorOpen,
    connection,
  } = useUi();

  return (
    <header className="flex h-full min-w-0 items-center gap-1.5 border-b border-line bg-panel px-2">
      <button
        type="button"
        className={clsx(iconBtn, 'shrink-0')}
        onClick={toggleThreads}
        aria-label="Toggle conversations"
        title="Toggle conversations"
        aria-expanded={threadsOpen}
      >
        <PanelLeft size={16} />
      </button>
      <span className="hidden shrink-0 px-1 text-sm font-semibold tracking-wide min-[640px]:inline">NEURIX AI</span>

      <nav className="flex min-w-0 items-center gap-0.5 overflow-x-auto whitespace-nowrap sm:ml-1 sm:gap-1" aria-label="Primary">
        {NAV.map(({ view: v, label, Icon }) => (
          <button
            key={v}
            type="button"
            onClick={() => setView(v)}
            aria-current={view === v ? 'page' : undefined}
            aria-label={label}
            title={label}
            className={clsx(
              'inline-flex h-11 min-w-11 shrink-0 items-center justify-center gap-1.5 rounded-md px-1.5 text-ink-dim hover:bg-raised hover:text-ink sm:px-2',
              view === v && 'bg-raised text-ink',
            )}
          >
            <Icon size={14} />
            <span className="hidden sm:inline">{label}</span>
          </button>
        ))}
      </nav>

      <div className="ml-auto flex items-center gap-1">
        <span
          role="status"
          aria-label={`Connection ${connection}`}
          className={clsx(
            'mr-0.5 inline-flex shrink-0 items-center gap-1.5 text-xs sm:mr-1',
            connection === 'connected' ? 'text-ok' : connection === 'offline' ? 'text-danger' : 'text-warn',
          )}
        >
          <span aria-hidden className="h-1.5 w-1.5 rounded-full bg-current" />
          <span className="hidden min-[640px]:inline">{connection}</span>
        </span>
        <VoiceControls variant="topbar" syncSettings />
        <button
          type="button"
          className={clsx(iconBtn, 'shrink-0')}
          onClick={toggleTheme}
          aria-label={theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'}
          title={theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'}
        >
          {theme === 'dark' ? <Sun size={16} /> : <Moon size={16} />}
        </button>
        <button
          type="button"
          className={clsx(iconBtn, 'shrink-0')}
          onClick={toggleInspector}
          aria-label="Toggle inspector"
          title="Toggle inspector"
          aria-expanded={inspectorOpen}
        >
          <PanelRight size={16} />
        </button>
      </div>
    </header>
  );
}

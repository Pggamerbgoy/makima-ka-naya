import { Dialog } from './Dialog';
import { Kbd } from './Kbd';

interface ShortcutHelpDialogProps {
  open: boolean;
  onClose: () => void;
}

const SHORTCUTS = [
  { keys: ['Ctrl/⌘', 'K'], label: 'Search threads' },
  { keys: ['Ctrl/⌘', 'Shift', 'O'], label: 'Create new chat session' },
  { keys: ['Ctrl/⌘', '/'], label: 'Focus message composer' },
  { keys: ['Esc'], label: 'Close open dialogs or panels' },
  { keys: ['Ctrl/⌘', '.'], label: 'Cancel active task run' },
  { keys: ['Ctrl/⌘', 'B'], label: 'Toggle conversations sidebar' },
  { keys: ['Ctrl/⌘', 'I'], label: 'Toggle inspector panel' },
  { keys: ['?'], label: 'Show keyboard shortcuts guide' },
];

export function ShortcutHelpDialog({ open, onClose }: ShortcutHelpDialogProps) {
  return (
    <Dialog open={open} onClose={onClose} title="Keyboard Shortcuts">
      <div className="space-y-2.5 p-1 text-xs">
        <p className="text-ink-dim mb-3">
          Boost your productivity using global keyboard shortcuts across NEURIX AI workbench.
        </p>
        <div className="divide-y divide-line/60">
          {SHORTCUTS.map((s, idx) => (
            <div key={idx} className="flex items-center justify-between py-2">
              <span className="text-ink">{s.label}</span>
              <div className="flex items-center gap-1">
                {s.keys.map((k, kIdx) => (
                  <Kbd key={kIdx}>{k}</Kbd>
                ))}
              </div>
            </div>
          ))}
        </div>
      </div>
    </Dialog>
  );
}

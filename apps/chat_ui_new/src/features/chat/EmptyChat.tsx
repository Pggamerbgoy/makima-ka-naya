/**
 * EmptyChat — starter placeholder when a thread has no messages yet.
 * Spec: UI_SPEC.md 5.2.
 */
import { MessageSquare, Sparkles, Terminal, Cpu } from 'lucide-react';
import { Kbd } from '../../components/Kbd';

export interface EmptyChatProps {
  onSelectPrompt: (prompt: string) => void;
}

const STARTER_PROMPTS = [
  {
    icon: Sparkles,
    title: 'Explain complex architecture',
    prompt: 'Can you break down how the event-driven WebSocket and run reducer pipeline functions in this UI?',
  },
  {
    icon: Terminal,
    title: 'Execute terminal diagnostics',
    prompt: 'Check the backend diagnostics and current memory/CPU telemetry.',
  },
  {
    icon: MessageSquare,
    title: 'Review recent commits',
    prompt: 'Review the latest changes in the repository and summarize key updates.',
  },
  {
    icon: Cpu,
    title: 'Refactor module design',
    prompt: 'Help me plan a clean, testable design for a new feature.',
  },
];

export function EmptyChat({ onSelectPrompt }: EmptyChatProps) {
  return (
    <div className="mx-auto flex w-full max-w-2xl flex-1 select-none flex-col items-center justify-center px-4 py-8 text-center sm:p-6">
      <div className="mb-4 flex h-10 w-10 items-center justify-center rounded-full bg-accent/10 text-accent">
        <Sparkles size={20} />
      </div>

      <h2 className="text-lg font-bold text-ink mb-1">What can I help you build?</h2>
      <p className="mb-6 max-w-md text-sm leading-relaxed text-ink-dim sm:mb-8 sm:text-xs">
        NEURIX AI is your personal desktop agent capable of executing local tools, managing system state, and generating artifacts.
      </p>

      <div className="mb-6 grid w-full grid-cols-1 gap-2.5 text-left sm:mb-8 sm:grid-cols-2 sm:gap-3">
        {STARTER_PROMPTS.map((item, index) => {
          const Icon = item.icon;
          return (
            <button
              key={item.title}
              type="button"
              onClick={() => onSelectPrompt(item.prompt)}
              className="group flex min-h-16 cursor-pointer flex-col rounded-lg border border-line bg-raised p-3 text-left transition-colors hover:border-line-strong hover:bg-overlay sm:min-h-20"
            >
              <div className="flex items-center gap-2 mb-1.5 text-ink-dim group-hover:text-accent transition-colors">
                <Icon size={14} />
                <span className="font-mono text-[10px] text-ink-faint">0{index + 1}</span>
                <span className="text-xs font-semibold text-ink">{item.title}</span>
              </div>
              <p className="line-clamp-2 text-xs leading-relaxed text-ink-faint">{item.prompt}</p>
            </button>
          );
        })}
      </div>

      <div className="flex flex-wrap items-center justify-center gap-x-4 gap-y-2 text-[11px] text-ink-faint">
        <span><Kbd>Enter</Kbd> send</span>
        <span><Kbd>Shift</Kbd> + <Kbd>Enter</Kbd> newline</span>
        <span><Kbd>⌘K</Kbd> search chats</span>
      </div>
    </div>
  );
}

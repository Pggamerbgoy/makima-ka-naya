/**
 * MessageList — scrollable conversation stream with auto-scroll stickiness, >200-message windowing, and polite live region.
 * Spec: UI_SPEC.md 5.2, 9, 10.
 */
import { type UIEvent, useEffect, useRef, useState } from 'react';
import { ArrowDown } from 'lucide-react';
import type { SessionMessage } from '../../protocol/types';
import type { RunState } from '../../state/runs';
import { Message } from './Message';
import { RunIndicator } from './RunIndicator';
import { Button } from '../../components/Button';

const WINDOW_THRESHOLD = 200;
const INITIAL_WINDOW = 120;
const WINDOW_STEP = 100;

export interface MessageListProps {
  messages: SessionMessage[];
  activeRun?: RunState | null;
  onRefreshRun?: () => void;
  onSelectSuggestion?: (suggestion: string) => void;
  onRegenerate?: (message: SessionMessage) => void;
}

export function MessageList({
  messages,
  activeRun,
  onRefreshRun,
  onSelectSuggestion,
  onRegenerate,
}: MessageListProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const [showJumpToBottom, setShowJumpToBottom] = useState(false);
  const [visibleCount, setVisibleCount] = useState(INITIAL_WINDOW);
  const isNearBottomRef = useRef(true);

  const isWindowed = messages.length > WINDOW_THRESHOLD;
  const startIndex = isWindowed ? Math.max(0, messages.length - visibleCount) : 0;
  const visibleMessages = isWindowed ? messages.slice(startIndex) : messages;

  function handleScroll(e: UIEvent<HTMLDivElement>) {
    const el = e.currentTarget;
    const distanceToBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    const nearBottom = distanceToBottom <= 80;
    isNearBottomRef.current = nearBottom;
    setShowJumpToBottom(!nearBottom);
  }

  function scrollToBottom(behavior: ScrollBehavior = 'smooth') {
    isNearBottomRef.current = true;
    setShowJumpToBottom(false);
    if (containerRef.current) {
      containerRef.current.scrollTo({
        top: containerRef.current.scrollHeight,
        behavior,
      });
    }
  }

  useEffect(() => {
    if (isNearBottomRef.current) {
      scrollToBottom('smooth');
    }
  }, [messages.length, activeRun?.statusStage, activeRun?.delta]);

  return (
    <div className="relative flex-1 min-h-0">
      <div
        ref={containerRef}
        role="log"
        aria-live="polite"
        aria-relevant="additions"
        aria-label="Conversation messages"
        onScroll={handleScroll}
        className="h-full overflow-y-auto px-4 py-4 space-y-4"
      >
        {isWindowed && startIndex > 0 && (
          <div className="text-center py-2">
            <Button
              variant="secondary"
              size="sm"
              onClick={() => setVisibleCount((c) => c + WINDOW_STEP)}
            >
              Load {Math.min(WINDOW_STEP, startIndex)} earlier messages ({startIndex} hidden)
            </Button>
          </div>
        )}

        {visibleMessages.map((msg, idx) => {
          const globalIndex = startIndex + idx;
          const isLastAssistant =
            msg.role === 'assistant' &&
            (globalIndex === messages.length - 1 ||
              messages.slice(globalIndex + 1).every((m) => m.role !== 'assistant'));

          return (
            <Message
              key={msg.id}
              message={msg}
              isLastAssistant={isLastAssistant}
              onSelectSuggestion={onSelectSuggestion}
              onRegenerate={onRegenerate}
            />
          );
        })}

        {activeRun && !activeRun.finalMessage && (
          <RunIndicator run={activeRun} onRefresh={onRefreshRun} />
        )}
      </div>

      {showJumpToBottom && (
        <div className="absolute bottom-4 left-1/2 -translate-x-1/2 z-10">
          <Button
            variant="secondary"
            size="sm"
            onClick={() => scrollToBottom('smooth')}
            className="rounded-full shadow-pop text-xs bg-overlay/95 backdrop-blur border-line"
          >
            <ArrowDown size={12} />
            <span>Jump to latest</span>
          </Button>
        </div>
      )}
    </div>
  );
}

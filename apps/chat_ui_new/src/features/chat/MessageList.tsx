/**
 * MessageList — scrollable conversation stream with auto-scroll stickiness, >200-message windowing, and polite live region.
 * Spec: UI_SPEC.md 5.2, 9, 10.
 */
import { type UIEvent, useEffect, useMemo, useRef, useState } from 'react';
import { ArrowDown } from 'lucide-react';
import type { SessionMessage } from '../../protocol/types';
import type { RunState } from '../../state/runs';
import { groupMessageVariants } from './chatHelpers';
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

  const groupedItems = useMemo(() => groupMessageVariants(messages), [messages]);
  const isRunning = Boolean(activeRun && !activeRun.finalMessage && !activeRun.error && !activeRun.cancelled);

  const isWindowed = groupedItems.length > WINDOW_THRESHOLD;
  const startIndex = isWindowed ? Math.max(0, groupedItems.length - visibleCount) : 0;
  const visibleGroups = isWindowed ? groupedItems.slice(startIndex) : groupedItems;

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
  }, [groupedItems.length, activeRun?.statusStage, activeRun?.delta]);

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

        {visibleGroups.map((group, idx) => {
          const globalIndex = startIndex + idx;
          const isLastAssistant =
            group.message.role === 'assistant' &&
            (globalIndex === groupedItems.length - 1 ||
              groupedItems.slice(globalIndex + 1).every((g) => g.message.role !== 'assistant'));

          return (
            <Message
              key={group.key}
              message={group.message}
              variants={group.variants}
              isLastAssistant={isLastAssistant}
              isRunning={isRunning}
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

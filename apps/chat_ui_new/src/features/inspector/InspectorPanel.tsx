import { type KeyboardEvent, useRef } from 'react';
import clsx from 'clsx';
import { useUi, type InspectorTab } from '../../state/ui';
import { ArtifactView } from './ArtifactView';
import { TraceView } from './TraceView';

const TABS: Array<{ id: InspectorTab; label: string }> = [
  { id: 'trace', label: 'Trace' },
  { id: 'artifacts', label: 'Artifacts' },
];

export function InspectorPanel() {
  const { inspectorTab, setInspectorTab } = useUi();
  const tabRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const handleTabKeyDown = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    let nextIndex: number | null = null;
    if (event.key === 'ArrowRight') nextIndex = (index + 1) % TABS.length;
    if (event.key === 'ArrowLeft') nextIndex = (index - 1 + TABS.length) % TABS.length;
    if (event.key === 'Home') nextIndex = 0;
    if (event.key === 'End') nextIndex = TABS.length - 1;
    if (nextIndex === null) return;
    event.preventDefault();
    const nextTab = TABS[nextIndex];
    tabRefs.current[nextIndex]?.focus();
    if (nextTab) setInspectorTab(nextTab.id);
  };

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div role="tablist" aria-label="Inspector" className="flex gap-1 border-b border-line p-2">
        {TABS.map((t, index) => (
          <button
            key={t.id}
            ref={(node) => { tabRefs.current[index] = node; }}
            type="button"
            role="tab"
            aria-selected={inspectorTab === t.id}
            aria-controls="inspector-panel"
            id={`inspector-tab-${t.id}`}
            tabIndex={inspectorTab === t.id ? 0 : -1}
            onClick={() => setInspectorTab(t.id)}
            onKeyDown={(event) => handleTabKeyDown(event, index)}
            className={clsx(
              'h-8 rounded-md px-3 text-ink-dim hover:bg-raised hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent cursor-pointer',
              inspectorTab === t.id && 'bg-raised text-ink',
            )}
          >
            {t.label}
          </button>
        ))}
      </div>
      <div
        role="tabpanel"
        id="inspector-panel"
        aria-labelledby={`inspector-tab-${inspectorTab}`}
        tabIndex={0}
        className="min-h-0 flex-1 overflow-auto focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-accent"
      >
        {inspectorTab === 'trace' ? <TraceView /> : <ArtifactView />}
      </div>
    </div>
  );
}

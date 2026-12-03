import { useEffect, useMemo, useRef, useState } from 'react';
import {
  Activity,
  Check,
  Columns2,
  Copy,
  Download,
  Edit3,
  Eye,
  FileText,
  Lightbulb,
  Maximize2,
  Pause,
  Play,
  RefreshCw,
  RotateCcw,
  Save,
  Sparkles,
  Wand2,
  X,
  Zap,
} from 'lucide-react';
import type { Artifact, Backend, Connector, StreamEvent, SystemStatus } from '../types';
import { downloadArtifact } from '../artifacts';
import { ArtifactCard, artifactText } from './ArtifactCard';
import { Button, EmptyState, SectionHeader, StatusBadge } from './ui';

const EMPTY_ARTIFACT: Artifact = { id: 'empty', kind: 'markdown', title: 'Untitled', content: '' };

export function ArtifactWorkspace({
  artifacts,
  onCanvas,
  onFullscreen,
}: {
  artifacts: Artifact[];
  onCanvas: (artifact: Artifact) => void;
  onFullscreen: (artifact: Artifact) => void;
}) {
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState('all');
  const kinds = [...new Set(artifacts.map((artifact) => artifact.kind))];
  const visible = artifacts.filter(
    (artifact) =>
      (filter === 'all' || artifact.kind === filter) &&
      `${artifact.title ?? ''} ${artifact.kind} ${artifact.language ?? ''}`
        .toLowerCase()
        .includes(query.toLowerCase()),
  );

  return (
    <section className="mk-workspace-panel" aria-label="Saved artifacts">
      <SectionHeader
        title="Saved artifacts"
        description="Inspect code blocks, tables, diagrams, media, and documents extracted from this session."
      />
      <div className="mk-workspace-toolbar">
        <input
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder="Search artifacts by title, language, or kind..."
          aria-label="Search artifacts"
        />
        <select
          value={filter}
          onChange={(event) => setFilter(event.target.value)}
          aria-label="Filter artifacts by type"
        >
          <option value="all">All types</option>
          {kinds.map((kind) => (
            <option key={kind} value={kind}>
              {kind}
            </option>
          ))}
        </select>
        <span className="mk-toolbar-count">{visible.length} items</span>
      </div>
      {visible.length ? (
        <div className="mk-artifact-grid">
          {visible.map((artifact) => (
            <ArtifactCard
              key={artifact.id}
              artifact={artifact}
              onCanvas={onCanvas}
              onFullscreen={onFullscreen}
            />
          ))}
        </div>
      ) : (
        <EmptyState
          text={
            artifacts.length
              ? 'No artifacts match this filter.'
              : 'Artifacts generated during your session will collect here.'
          }
        />
      )}
    </section>
  );
}

export function TelemetryWorkspace({
  system,
  backends,
  connectors,
  events,
  cache,
  onRefresh,
}: {
  system: Record<string, number>;
  backends: Backend[];
  connectors: Connector[];
  events: Array<Record<string, unknown>> | StreamEvent[];
  cache?: SystemStatus['providers']['cache'];
  onRefresh: () => Promise<void>;
}) {
  const [streamPaused, setStreamPaused] = useState(false);
  const [eventFilter, setEventFilter] = useState('');

  const cpu = Number(system.cpu_percent ?? 0);
  const ram = Number(system.ram_percent ?? 0);
  const disk = Number(system.disk_percent ?? 0);

  const metrics = [
    { label: 'CPU utilization', value: cpu, suffix: '%', tone: cpu > 85 ? ('warn' as const) : ('good' as const), note: cpu > 85 ? 'High load' : 'Normal' },
    { label: 'Memory usage', value: ram, suffix: '%', tone: ram > 85 ? ('warn' as const) : ('good' as const), note: ram > 85 ? 'High usage' : 'Healthy' },
    { label: 'Disk occupancy', value: disk, suffix: '%', tone: disk > 90 ? ('warn' as const) : ('good' as const), note: disk > 90 ? 'Low free space' : 'Nominal' },
  ];

  const [frozenEvents, setFrozenEvents] = useState(events);
  useEffect(() => {
    if (!streamPaused) setFrozenEvents(events);
  }, [events, streamPaused]);

  const displayEvents = useMemo(() => {
    const q = eventFilter.trim().toLowerCase();
    const list = frozenEvents.slice(-50).reverse();
    if (!q) return list;
    return list.filter((item) => JSON.stringify(item).toLowerCase().includes(q));
  }, [eventFilter, frozenEvents]);

  return (
    <section className="mk-workspace-panel" aria-label="Telemetry and system health">
      <SectionHeader
        title="System telemetry"
        description="Host utilization, KV prompt cache efficiency, provider cascade readiness, and live event stream."
        action={
          <Button onClick={() => void onRefresh()}>
            <Activity size={14} aria-hidden="true" />
            <span>Refresh telemetry</span>
          </Button>
        }
      />

      <div className="mk-metric-grid">
        {metrics.map((metric) => (
          <div className="mk-metric-card" key={metric.label}>
            <div className="mk-metric-head">
              <span>{metric.label}</span>
              <StatusBadge value={metric.note} tone={metric.tone} />
            </div>
            <div className="mk-metric-main-row">
              <div className="mk-metric-val">
                {metric.value.toFixed(1)}
                <span>{metric.suffix}</span>
              </div>
              <svg className="mk-metric-gauge" width="48" height="48" viewBox="0 0 48 48" aria-hidden="true">
                <circle cx="24" cy="24" r="20" className="mk-gauge-bg" />
                <circle
                  cx="24"
                  cy="24"
                  r="20"
                  className={`mk-gauge-fill tone-${metric.tone}`}
                  strokeDasharray={2 * Math.PI * 20}
                  strokeDashoffset={2 * Math.PI * 20 * (1 - Math.min(100, Math.max(0, metric.value)) / 100)}
                />
              </svg>
            </div>
            <div className="mk-metric-bar" aria-hidden="true">
              <div
                className={`mk-metric-fill tone-${metric.tone}`}
                style={{ width: `${Math.min(100, Math.max(0, metric.value))}%` }}
              />
            </div>
          </div>
        ))}
      </div>

      {cache && (
        <div className="mk-telemetry-card mk-cache-banner">
          <div className="mk-card-head">
            <div className="flex items-center gap-2">
              <Zap size={15} className="mk-accent-icon shrink-0" aria-hidden="true" />
              <h3>Prompt cache efficiency</h3>
            </div>
            <StatusBadge
              value={`${(cache.cache_hit_rate * 100).toFixed(0)}% hit rate`}
              tone={cache.cache_hit_rate > 0.2 ? 'good' : 'neutral'}
            />
          </div>
          <div className="mk-cache-visual-wrap" aria-hidden="true">
            <div className="mk-cache-visual-track">
              <div
                className="mk-cache-visual-fill"
                style={{ width: `${Math.min(100, Math.max(0, cache.cache_hit_rate * 100))}%` }}
              />
            </div>
          </div>
          <div className="mk-cache-stats">
            <div>
              <small>Cache hits</small>
              <strong>
                {cache.cache_hits} / {cache.total_requests}
              </strong>
            </div>
            <div>
              <small>Cached tokens</small>
              <strong>{cache.total_cached_tokens.toLocaleString()}</strong>
            </div>
            <div>
              <small>Prompt tokens</small>
              <strong>{cache.total_prompt_tokens.toLocaleString()}</strong>
            </div>
            <div>
              <small>Estimated savings</small>
              <strong>{cache.estimated_token_savings_pct.toFixed(1)}%</strong>
            </div>
          </div>
        </div>
      )}

      <div className="mk-telemetry-columns">
        <div className="mk-telemetry-card">
          <div className="mk-card-head">
            <h3>Provider cascade</h3>
            <StatusBadge
              value={`${backends.filter((backend) => backend.available).length} ready`}
              tone={backends.some((backend) => backend.available) ? 'good' : 'bad'}
            />
          </div>
          {backends.length ? (
            <div className="mk-telemetry-list">
              {backends.map((backend) => (
                <div className="mk-telemetry-row" key={backend.id}>
                  <div className="mk-telemetry-row-copy">
                    <strong>{backend.model || backend.id}</strong>
                    <small>
                      {backend.adapter}
                      {backend.latency_tier ? `, ${backend.latency_tier}` : ''}
                      {typeof backend.latency_ms === 'number' ? `, ${backend.latency_ms}ms` : ''}
                    </small>
                  </div>
                  <StatusBadge
                    value={
                      backend.available
                        ? 'Ready'
                        : backend.quota_exhausted
                          ? 'Exhausted'
                          : 'Offline'
                    }
                    tone={backend.available ? 'good' : backend.quota_exhausted ? 'warn' : 'bad'}
                  />
                </div>
              ))}
            </div>
          ) : (
            <EmptyState text="Provider data unavailable." />
          )}
        </div>

        <div className="mk-telemetry-card">
          <div className="mk-card-head">
            <h3>Connectors</h3>
            <span className="mk-mono-meta">
              {connectors.filter((connector) => connector.enabled).length}/{connectors.length} enabled
            </span>
          </div>
          {connectors.length ? (
            <div className="mk-telemetry-list">
              {connectors.map((connector) => (
                <div className="mk-telemetry-row" key={connector.id}>
                  <div className="mk-telemetry-row-copy">
                    <strong>{connector.name || connector.id}</strong>
                    <small>{connector.category || 'integration'}</small>
                  </div>
                  <StatusBadge
                    value={connector.health}
                    tone={
                      connector.health === 'ready'
                        ? 'good'
                        : connector.health === 'disabled'
                          ? 'neutral'
                          : 'warn'
                    }
                  />
                </div>
              ))}
            </div>
          ) : (
            <EmptyState text="No connectors reported." />
          )}
        </div>
      </div>

      <div className="mk-telemetry-card">
        <div className="mk-card-head">
          <div className="mk-card-head-title">
            <h3>Event log</h3>
            <span className="mk-mono-meta">{displayEvents.length} shown</span>
          </div>
          <div className="mk-card-head-tools">
            <input
              value={eventFilter}
              onChange={(e) => setEventFilter(e.target.value)}
              placeholder="Filter events..."
              aria-label="Filter telemetry events"
            />
            <Button
              onClick={() => setStreamPaused((prev) => !prev)}
              aria-pressed={streamPaused}
            >
              {streamPaused ? (
                <Play size={13} aria-hidden="true" />
              ) : (
                <Pause size={13} aria-hidden="true" />
              )}
              <span>{streamPaused ? 'Resume' : 'Pause'}</span>
            </Button>
          </div>
        </div>
        {displayEvents.length ? (
          <div className="mk-event-list">
            {displayEvents.map((event, index) => (
              <code key={index}>{JSON.stringify(event)}</code>
            ))}
          </div>
        ) : (
          <EmptyState text={events.length ? 'No events match this filter.' : 'No telemetry events yet.'} />
        )}
      </div>
    </section>
  );
}

export function CanvasPanel({
  artifact,
  onClose,
  onFullscreen,
  onUpdateArtifact,
  onAskMakima,
}: {
  artifact: Artifact | null;
  onClose: () => void;
  onFullscreen?: (artifact: Artifact) => void;
  onUpdateArtifact?: (updated: Artifact) => void;
  onAskMakima?: (instruction: string, currentContent: string, artifact: Artifact) => void;
}) {
  const safeArtifact = artifact ?? EMPTY_ARTIFACT;
  const initialContent = useMemo(() => artifactText(safeArtifact), [safeArtifact]);

  const [buffer, setBuffer] = useState(initialContent);
  const [debouncedBuffer, setDebouncedBuffer] = useState(initialContent);
  const [mode, setMode] = useState<'edit' | 'preview' | 'split'>('edit');
  const [copied, setCopied] = useState(false);
  const [aiPrompt, setAiPrompt] = useState('');
  const [aiOpen, setAiOpen] = useState(true);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const gutterRef = useRef<HTMLDivElement>(null);
  const copyTimerRef = useRef<number | null>(null);

  useEffect(() => {
    setBuffer(initialContent);
    setDebouncedBuffer(initialContent);
  }, [initialContent, safeArtifact.id]);

  useEffect(() => {
    if (safeArtifact.kind === 'diagram' || safeArtifact.kind === 'chart') {
      const timer = window.setTimeout(() => setDebouncedBuffer(buffer), 180);
      return () => window.clearTimeout(timer);
    }
    setDebouncedBuffer(buffer);
    return undefined;
  }, [safeArtifact.kind, buffer]);

  useEffect(
    () => () => {
      if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current);
    },
    [],
  );

  const previewArtifact: Artifact = useMemo(
    () => ({
      ...safeArtifact,
      content: debouncedBuffer,
      data:
        safeArtifact.kind === 'chart' || safeArtifact.kind === 'json'
          ? (() => {
              try {
                return JSON.parse(debouncedBuffer);
              } catch {
                return safeArtifact.data;
              }
            })()
          : safeArtifact.data,
    }),
    [safeArtifact, debouncedBuffer],
  );

  const lines = useMemo(() => buffer.split('\n'), [buffer]);

  if (!artifact) return null;

  const isDirty = buffer !== initialContent;

  const handleCopy = async () => {
    try {
      await navigator.clipboard?.writeText(buffer);
      setCopied(true);
      if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current);
      copyTimerRef.current = window.setTimeout(() => setCopied(false), 1200);
    } catch {
      /* clipboard unavailable */
    }
  };

  const handleSave = () => {
    if (!onUpdateArtifact) return;
    onUpdateArtifact({ ...artifact, content: buffer });
  };

  const handleRevert = () => {
    setBuffer(initialContent);
    setDebouncedBuffer(initialContent);
  };

  const handleDownload = () => {
    downloadArtifact({ ...artifact, content: buffer });
  };

  const handleEditorScroll = (e: React.UIEvent<HTMLTextAreaElement>) => {
    if (gutterRef.current) {
      gutterRef.current.scrollTop = e.currentTarget.scrollTop;
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Tab') {
      e.preventDefault();
      const target = e.currentTarget;
      const start = target.selectionStart;
      const end = target.selectionEnd;
      const spaces = '  ';
      const next = buffer.substring(0, start) + spaces + buffer.substring(end);
      setBuffer(next);
      window.requestAnimationFrame(() => {
        target.selectionStart = target.selectionEnd = start + spaces.length;
      });
    } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') {
      e.preventDefault();
      handleSave();
    }
  };

  const handleQuickAiAction = (action: string) => {
    if (!onAskMakima) return;
    onAskMakima(action, buffer, artifact);
  };

  const handleCustomAiSubmit = (e?: React.FormEvent) => {
    if (e) e.preventDefault();
    if (!aiPrompt.trim() || !onAskMakima) return;
    onAskMakima(aiPrompt.trim(), buffer, artifact);
    setAiPrompt('');
  };

  return (
    <aside className="mk-canvas-drawer" aria-label="Canvas Workspace">
      <header className="mk-canvas-header">
        <div className="mk-canvas-title-wrap">
          <div className="mk-canvas-meta-row">
            <span className="mk-canvas-tag">Canvas</span>
            <StatusBadge
              value={isDirty ? 'Unsaved edits' : 'Synced'}
              tone={isDirty ? 'warn' : 'good'}
            />
          </div>
          <h3 className="truncate">{artifact.title ?? artifact.kind}</h3>
        </div>
        <div className="mk-canvas-actions">
          {onFullscreen && (
            <Button
              onClick={() => onFullscreen(previewArtifact)}
              title="Fullscreen"
              aria-label="Fullscreen Canvas"
            >
              <Maximize2 size={14} aria-hidden="true" />
            </Button>
          )}
          <Button onClick={onClose} title="Close Canvas" aria-label="Close Canvas">
            <X size={15} aria-hidden="true" />
          </Button>
        </div>
      </header>

      <div className="mk-canvas-toolbar">
        <div className="mk-segmented" role="tablist" aria-label="Canvas view mode">
          <button
            type="button"
            role="tab"
            aria-selected={mode === 'edit'}
            className={`mk-seg-btn ${mode === 'edit' ? 'is-active' : ''}`}
            onClick={() => setMode('edit')}
          >
            <Edit3 size={13} aria-hidden="true" />
            <span>Edit</span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={mode === 'preview'}
            className={`mk-seg-btn ${mode === 'preview' ? 'is-active' : ''}`}
            onClick={() => setMode('preview')}
          >
            <Eye size={13} aria-hidden="true" />
            <span>Preview</span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={mode === 'split'}
            className={`mk-seg-btn ${mode === 'split' ? 'is-active' : ''}`}
            onClick={() => setMode('split')}
          >
            <Columns2 size={13} aria-hidden="true" />
            <span>Split</span>
          </button>
        </div>

        <div className="mk-canvas-btn-group">
          <Button
            onClick={handleSave}
            disabled={!isDirty}
            className={isDirty ? 'is-primary' : ''}
            title="Save changes (Ctrl+S)"
            aria-label="Save changes"
          >
            <Save size={13} aria-hidden="true" />
            <span>Save</span>
          </Button>
          <Button
            onClick={handleRevert}
            disabled={!isDirty}
            title="Revert edits"
            aria-label="Revert changes"
          >
            <RotateCcw size={13} aria-hidden="true" />
          </Button>
          <Button onClick={handleCopy} title="Copy buffer" aria-label="Copy buffer">
            {copied ? <Check size={13} aria-hidden="true" /> : <Copy size={13} aria-hidden="true" />}
          </Button>
          <Button onClick={handleDownload} title="Download file" aria-label="Download file">
            <Download size={13} aria-hidden="true" />
          </Button>
        </div>
      </div>

      <div className={`mk-canvas-body mode-${mode}`}>
        {(mode === 'edit' || mode === 'split') && (
          <div className="mk-canvas-editor">
            <div ref={gutterRef} className="mk-canvas-gutter" aria-hidden="true">
              {lines.map((_, i) => (
                <span key={i}>{i + 1}</span>
              ))}
            </div>
            <textarea
              ref={textareaRef}
              className="mk-canvas-textarea"
              value={buffer}
              onChange={(e) => setBuffer(e.target.value)}
              onScroll={handleEditorScroll}
              onKeyDown={handleKeyDown}
              spellCheck={false}
              placeholder="Edit content here..."
              aria-label="Canvas content editor"
            />
          </div>
        )}

        {(mode === 'preview' || mode === 'split') && (
          <div className="mk-canvas-preview">
            <ArtifactCard
              artifact={previewArtifact}
              onCanvas={() => undefined}
              onFullscreen={onFullscreen}
            />
          </div>
        )}
      </div>

      {onAskMakima && (
        <div className="mk-canvas-assist">
          <div className="mk-canvas-assist-head">
            <div className="mk-canvas-assist-title">
              <Sparkles size={13} className="mk-accent-icon" aria-hidden="true" />
              <strong>Makima Canvas Assistant</strong>
            </div>
            <button
              type="button"
              className="mk-link-btn"
              onClick={() => setAiOpen((prev) => !prev)}
              aria-expanded={aiOpen}
            >
              {aiOpen ? 'Hide' : 'Show'}
            </button>
          </div>

          {aiOpen && (
            <div className="mk-canvas-assist-body">
              <div className="mk-canvas-chips">
                <button
                  type="button"
                  className="mk-assist-chip"
                  onClick={() =>
                    handleQuickAiAction('Fix bugs, improve edge case handling, and optimize this code.')
                  }
                >
                  <Zap size={12} aria-hidden="true" />
                  <span>Fix bugs &amp; optimize</span>
                </button>
                <button
                  type="button"
                  className="mk-assist-chip"
                  onClick={() =>
                    handleQuickAiAction('Add comprehensive comments, types, and documentation.')
                  }
                >
                  <FileText size={12} aria-hidden="true" />
                  <span>Add comments &amp; docs</span>
                </button>
                <button
                  type="button"
                  className="mk-assist-chip"
                  onClick={() =>
                    handleQuickAiAction(
                      'Refactor for clarity, clean architecture, and modern best practices.',
                    )
                  }
                >
                  <RefreshCw size={12} aria-hidden="true" />
                  <span>Refactor structure</span>
                </button>
                <button
                  type="button"
                  className="mk-assist-chip"
                  onClick={() =>
                    handleQuickAiAction('Explain line-by-line how this works and highlight key logic.')
                  }
                >
                  <Lightbulb size={12} aria-hidden="true" />
                  <span>Explain logic</span>
                </button>
              </div>

              <form className="mk-canvas-form" onSubmit={handleCustomAiSubmit}>
                <input
                  type="text"
                  value={aiPrompt}
                  onChange={(e) => setAiPrompt(e.target.value)}
                  placeholder="Ask Makima to modify or review this buffer..."
                  aria-label="Canvas instruction"
                />
                <Button
                  type="submit"
                  disabled={!aiPrompt.trim()}
                  className="is-primary"
                  aria-label="Submit instruction to Makima"
                >
                  <Wand2 size={13} aria-hidden="true" />
                  <span>Ask</span>
                </Button>
              </form>
            </div>
          )}
        </div>
      )}

      <footer className="mk-canvas-footer">
        <span className="mk-mono-meta">
          {lines.length} lines, {buffer.length} chars
        </span>
        <span className="mk-chip-mini">{artifact.language || artifact.kind}</span>
      </footer>
    </aside>
  );
}

export function FullscreenArtifact({
  artifact,
  onClose,
}: {
  artifact: Artifact | null;
  onClose: () => void;
}) {
  const closeRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!artifact) return undefined;
    const prevFocus = document.activeElement as HTMLElement | null;
    closeRef.current?.focus();
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        onClose();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => {
      window.removeEventListener('keydown', handleKeyDown);
      prevFocus?.focus?.();
    };
  }, [artifact, onClose]);

  if (!artifact) return null;

  return (
    <div
      className="mk-fullscreen-overlay"
      role="dialog"
      aria-modal="true"
      aria-labelledby="fullscreen-artifact-title"
    >
      <div className="mk-fullscreen-head">
        <div>
          <span className="mk-chip-mini">Fullscreen artifact</span>
          <h2 id="fullscreen-artifact-title">{artifact.title ?? artifact.kind}</h2>
        </div>
        <div className="mk-canvas-actions">
          <Button onClick={() => downloadArtifact(artifact)}>
            <Download size={14} aria-hidden="true" />
            <span>Download</span>
          </Button>
          <button
            ref={closeRef}
            type="button"
            className="mk-btn"
            onClick={onClose}
            aria-label="Close fullscreen"
          >
            <X size={15} aria-hidden="true" />
          </button>
        </div>
      </div>
      <div className="mk-fullscreen-body">
        <ArtifactCard artifact={artifact} onCanvas={() => undefined} />
      </div>
    </div>
  );
}

/**
 * JsonViewer — collapsible JSON structure viewer with string truncation.
 * Spec: UI_SPEC.md 5.2, 5.3.
 * Collapsed by default; truncates long values (>120 chars) with "show more".
 */
import { useState } from 'react';
import { ChevronDown, ChevronRight, Copy, Check } from 'lucide-react';
import clsx from 'clsx';
import { copyToClipboard } from '../lib/clipboard';
import { IconButton } from './IconButton';

export interface JsonViewerProps {
  data: unknown;
  initialExpanded?: boolean;
  maxStringLength?: number;
  className?: string;
}

export function JsonViewer({
  data,
  initialExpanded = false,
  maxStringLength = 120,
  className,
}: JsonViewerProps) {
  const [copied, setCopied] = useState(false);
  const [expanded, setExpanded] = useState(initialExpanded);

  async function handleCopy() {
    const text = typeof data === 'string' ? data : JSON.stringify(data, null, 2);
    if (await copyToClipboard(text)) {
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    }
  }

  return (
    <div className={clsx('rounded bg-raised/70 border border-line text-xs font-mono', className)}>
      <div className="flex items-center justify-between px-2.5 py-1.5 border-b border-line/40 bg-panel/60">
        <button
          type="button"
          onClick={() => setExpanded((p) => !p)}
          className="flex items-center gap-1.5 text-ink-dim hover:text-ink cursor-pointer"
        >
          {expanded ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
          <span className="font-semibold text-[11px]">JSON Payload</span>
        </button>

        <IconButton
          label={copied ? 'Copied JSON' : 'Copy JSON'}
          size="sm"
          onClick={handleCopy}
          className="h-5 w-5"
        >
          {copied ? <Check size={11} className="text-ok" /> : <Copy size={11} />}
        </IconButton>
      </div>

      {expanded && (
        <div className="p-2.5 overflow-x-auto text-[11px] leading-relaxed">
          <JsonNode value={data} maxStringLength={maxStringLength} depth={0} />
        </div>
      )}
    </div>
  );
}

function JsonNode({
  value,
  maxStringLength,
  depth,
}: {
  value: unknown;
  maxStringLength: number;
  depth: number;
}) {
  const [showFullString, setShowFullString] = useState(false);
  const [collapsed, setCollapsed] = useState(depth > 1);

  if (value === null) return <span className="text-ink-faint">null</span>;
  if (value === undefined) return <span className="text-ink-faint">undefined</span>;

  if (typeof value === 'boolean') {
    return <span className="text-warn">{value ? 'true' : 'false'}</span>;
  }

  if (typeof value === 'number') {
    return <span className="text-info">{value}</span>;
  }

  if (typeof value === 'string') {
    const isLong = value.length > maxStringLength;
    const displayText = isLong && !showFullString ? `${value.slice(0, maxStringLength)}…` : value;

    return (
      <span className="text-ok break-all">
        &ldquo;{displayText}&rdquo;
        {isLong && (
          <button
            type="button"
            onClick={() => setShowFullString((p) => !p)}
            className="ml-1 text-[10px] text-accent hover:underline cursor-pointer"
          >
            {showFullString ? '(show less)' : '(show more)'}
          </button>
        )}
      </span>
    );
  }

  if (Array.isArray(value)) {
    if (value.length === 0) return <span>[]</span>;

    return (
      <div className="pl-3 border-l border-line/50">
        <button
          type="button"
          onClick={() => setCollapsed((p) => !p)}
          className="text-ink-faint hover:text-ink cursor-pointer inline-flex items-center gap-1"
        >
          {collapsed ? <ChevronRight size={11} /> : <ChevronDown size={11} />}
          <span>Array({value.length})</span>
        </button>
        {!collapsed && (
          <div className="space-y-1 mt-0.5">
            {value.map((item, idx) => (
              <div key={idx} className="flex items-start gap-1">
                <span className="text-ink-faint select-none">{idx}:</span>
                <JsonNode value={item} maxStringLength={maxStringLength} depth={depth + 1} />
              </div>
            ))}
          </div>
        )}
      </div>
    );
  }

  if (typeof value === 'object') {
    const entries = Object.entries(value as Record<string, unknown>);
    if (entries.length === 0) return <span>{'{ }'}</span>;

    return (
      <div className="pl-3 border-l border-line/50">
        <button
          type="button"
          onClick={() => setCollapsed((p) => !p)}
          className="text-ink-faint hover:text-ink cursor-pointer inline-flex items-center gap-1"
        >
          {collapsed ? <ChevronRight size={11} /> : <ChevronDown size={11} />}
          <span>{'{ ' + entries.length + ' keys }'}</span>
        </button>
        {!collapsed && (
          <div className="space-y-1 mt-0.5">
            {entries.map(([k, v]) => (
              <div key={k} className="flex items-start gap-1">
                <span className="text-accent font-medium">{k}:</span>
                <JsonNode value={v} maxStringLength={maxStringLength} depth={depth + 1} />
              </div>
            ))}
          </div>
        )}
      </div>
    );
  }

  return <span>{String(value)}</span>;
}

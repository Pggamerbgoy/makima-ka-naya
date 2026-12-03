import { memo, useEffect, useMemo, useRef, useState } from 'react';
import {
  Activity,
  AudioLines,
  Check,
  Code2,
  Copy,
  Download,
  ExternalLink,
  Eye,
  EyeOff,
  FileJson,
  FileText,
  Image as ImageIcon,
  LayoutDashboard,
  Maximize2,
  PanelRight,
  RefreshCw,
  Table2,
  Video,
} from 'lucide-react';
import type { Artifact } from '../types';
import { artifactFileName, downloadArtifact, safeArtifactUrl, sanitizeArtifactHtml } from '../artifacts';
import { Button, EmptyState } from './ui';

export function artifactText(artifact: Artifact): string {
  return (
    artifact.content ??
    (typeof artifact.data === 'string' ? artifact.data : JSON.stringify(artifact.data ?? '', null, 2))
  );
}

const ArtifactActions = memo(function ArtifactActions({
  artifact,
  onCanvas,
  onFullscreen,
}: {
  artifact: Artifact;
  onCanvas: (artifact: Artifact) => void;
  onFullscreen?: (artifact: Artifact) => void;
}) {
  const [copied, setCopied] = useState(false);
  const timerRef = useRef<number | null>(null);

  useEffect(
    () => () => {
      if (timerRef.current !== null) window.clearTimeout(timerRef.current);
    },
    [],
  );

  const copy = async () => {
    try {
      await navigator.clipboard?.writeText(artifactText(artifact));
      setCopied(true);
      if (timerRef.current !== null) window.clearTimeout(timerRef.current);
      timerRef.current = window.setTimeout(() => setCopied(false), 1200);
    } catch {
      /* clipboard denied */
    }
  };

  return (
    <div className="mk-artifact-actions">
      {onFullscreen && (
        <Button
          title="Fullscreen preview"
          aria-label="Fullscreen preview"
          onClick={() => onFullscreen(artifact)}
        >
          <Maximize2 size={13} aria-hidden="true" />
        </Button>
      )}
      <Button title="Open in Canvas" aria-label="Open in Canvas" onClick={() => onCanvas(artifact)}>
        <PanelRight size={13} aria-hidden="true" />
      </Button>
      <Button title={copied ? 'Copied' : 'Copy'} aria-label={copied ? 'Copied' : 'Copy'} onClick={copy}>
        {copied ? <Check size={13} aria-hidden="true" /> : <Copy size={13} aria-hidden="true" />}
      </Button>
      {artifact.downloadable !== false && (
        <Button
          title={`Download ${artifactFileName(artifact)}`}
          aria-label={`Download ${artifactFileName(artifact)}`}
          onClick={() => downloadArtifact(artifact)}
        >
          <Download size={13} aria-hidden="true" />
        </Button>
      )}
    </div>
  );
});

const CodeCard = memo(function CodeCard({
  artifact,
  onCanvas,
  onFullscreen,
}: {
  artifact: Artifact;
  onCanvas: (artifact: Artifact) => void;
  onFullscreen?: (artifact: Artifact) => void;
}) {
  const code = artifact.content ?? '';
  return (
    <section className="mk-artifact-card">
      <header className="mk-artifact-head">
        <div className="mk-artifact-title">
          <Code2 size={15} className="mk-accent-icon shrink-0" aria-hidden="true" />
          <span className="truncate">{artifact.title ?? 'Code'}</span>
          <span className="mk-chip-mini">{artifact.language || 'text'}</span>
        </div>
        <ArtifactActions artifact={artifact} onCanvas={onCanvas} onFullscreen={onFullscreen} />
      </header>
      <div className="mk-code-scroll">
        <pre>
          <code>
            {code.split('\n').map((line, index) => (
              <span className="mk-code-line" key={`${index}-${line}`}>
                <span className="mk-code-ln" aria-hidden="true">
                  {index + 1}
                </span>
                <span>{line || ' '}</span>
              </span>
            ))}
          </code>
        </pre>
      </div>
    </section>
  );
});

const TableCard = memo(function TableCard({
  artifact,
  onCanvas,
  onFullscreen,
}: {
  artifact: Artifact;
  onCanvas: (artifact: Artifact) => void;
  onFullscreen?: (artifact: Artifact) => void;
}) {
  const parsed = useMemo(() => {
    const data = artifact.data as { headers?: string[]; rows?: string[][] } | undefined;
    if (data?.headers?.length) return { headers: data.headers, rows: data.rows ?? [] };
    const lines = (artifact.content ?? '')
      .trim()
      .split(/\r?\n/)
      .filter(Boolean)
      .map((line) => line.split(',').map((value) => value.trim()));
    return { headers: lines[0] ?? [], rows: lines.slice(1) };
  }, [artifact.data, artifact.content]);

  const [sort, setSort] = useState<{ index: number; direction: 'asc' | 'desc' } | null>(null);

  const rows = useMemo(() => {
    if (!sort) return parsed.rows;
    return [...parsed.rows].sort((a, b) => {
      const result = (a[sort.index] ?? '').localeCompare(b[sort.index] ?? '', undefined, {
        numeric: true,
      });
      return sort.direction === 'asc' ? result : -result;
    });
  }, [parsed.rows, sort]);

  const csv = useMemo(
    () =>
      [parsed.headers, ...rows]
        .map((row) => row.map((value) => `"${String(value).replaceAll('"', '""')}"`).join(','))
        .join('\n'),
    [parsed.headers, rows],
  );

  const tableArtifact = useMemo(() => ({ ...artifact, content: csv }), [artifact, csv]);

  return (
    <section className="mk-artifact-card">
      <header className="mk-artifact-head">
        <div className="mk-artifact-title">
          <Table2 size={15} className="mk-accent-icon shrink-0" aria-hidden="true" />
          <span className="truncate">{artifact.title ?? 'Table'}</span>
          <span className="mk-chip-mini">{rows.length} rows</span>
        </div>
        <ArtifactActions artifact={tableArtifact} onCanvas={onCanvas} onFullscreen={onFullscreen} />
      </header>
      {parsed.headers.length ? (
        <div className="mk-table-scroll">
          <table className="mk-data-table">
            <thead>
              <tr>
                {parsed.headers.map((header, index) => {
                  const active = sort?.index === index;
                  const dirLabel = active ? (sort.direction === 'asc' ? 'ASC' : 'DESC') : 'SORT';
                  return (
                    <th key={`${header}-${index}`}>
                      <button
                        type="button"
                        onClick={() =>
                          setSort((current) =>
                            current?.index === index && current.direction === 'asc'
                              ? { index, direction: 'desc' }
                              : { index, direction: 'asc' },
                          )
                        }
                      >
                        <span>{header}</span>
                        <span className="mk-sort-tag">{dirLabel}</span>
                      </button>
                    </th>
                  );
                })}
              </tr>
            </thead>
            <tbody>
              {rows.map((row, rowIndex) => (
                <tr key={rowIndex}>
                  {parsed.headers.map((_, columnIndex) => (
                    <td key={columnIndex}>{row[columnIndex] ?? '-'}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <EmptyState text="No table data" />
      )}
    </section>
  );
});

const ChartCard = memo(function ChartCard({
  artifact,
  onCanvas,
  onFullscreen,
}: {
  artifact: Artifact;
  onCanvas: (artifact: Artifact) => void;
  onFullscreen?: (artifact: Artifact) => void;
}) {
  const raw = artifact.data as
    | { labels?: string[]; values?: number[]; type?: string }
    | Array<{ label: string; value: number }>
    | undefined;
  const chartType = Array.isArray(raw) ? 'line' : raw?.type === 'bar' ? 'bar' : 'line';

  const { points, max } = useMemo(() => {
    const pts = Array.isArray(raw)
      ? raw
      : (raw?.labels ?? []).map((label, index) => ({
          label,
          value: Number(raw?.values?.[index] ?? 0),
        }));
    const m = Math.max(...pts.map((point) => point.value), 1);
    return { points: pts, max: m };
  }, [raw]);

  const width = 540;
  const height = 200;
  const padX = 48;
  const plotW = width - padX * 2;
  const plotBottom = 152;
  const plotHeight = 112;

  return (
    <section className="mk-artifact-card">
      <header className="mk-artifact-head">
        <div className="mk-artifact-title">
          <Activity size={15} className="mk-accent-icon shrink-0" aria-hidden="true" />
          <span className="truncate">{artifact.title ?? 'Chart'}</span>
          <span className="mk-chip-mini">{chartType}</span>
        </div>
        <ArtifactActions artifact={artifact} onCanvas={onCanvas} onFullscreen={onFullscreen} />
      </header>

      {points.length ? (
        <figure className="mk-chart-wrap">
          <svg
            viewBox={`0 0 ${width} ${height}`}
            role="img"
            aria-label={`${artifact.title ?? 'Chart'} (${chartType}): ${points
              .map((p) => `${p.label} ${p.value}`)
              .join(', ')}`}
          >
            {[0, 0.5, 1].map((tick) => {
              const y = plotBottom - tick * plotHeight;
              return (
                <line
                  key={tick}
                  x1={padX - 8}
                  y1={y}
                  x2={width - padX + 8}
                  y2={y}
                  className="mk-chart-grid"
                />
              );
            })}
            {points.map((point, index) => {
              const stepX = points.length === 1 ? plotW / 2 : index * (plotW / (points.length - 1));
              const x = padX + (points.length === 1 ? plotW / 2 : stepX);
              const valRatio = Math.max(0, Math.min(1, point.value / max));
              const y = plotBottom - valRatio * plotHeight;

              if (chartType === 'bar') {
                const slotW = plotW / Math.max(points.length, 1);
                const barW = Math.min(36, Math.max(12, slotW * 0.56));
                const bx = padX + index * slotW + (slotW - barW) / 2;
                const bh = Math.max(4, valRatio * plotHeight);
                const by = plotBottom - bh;
                return (
                  <g key={`${point.label}-${index}`}>
                    <rect x={bx} y={by} width={barW} height={bh} rx={3} className="mk-chart-bar" />
                    <text x={bx + barW / 2} y={by - 6} textAnchor="middle" className="mk-chart-val">
                      {point.value}
                    </text>
                    <text x={bx + barW / 2} y={176} textAnchor="middle" className="mk-chart-label">
                      {point.label.slice(0, 12)}
                    </text>
                  </g>
                );
              }

              const previous = index > 0 ? points[index - 1] : null;
              const prevX = padX + (index - 1) * (plotW / Math.max(points.length - 1, 1));
              const prevY =
                previous !== null
                  ? plotBottom - Math.max(0, Math.min(1, previous.value / max)) * plotHeight
                  : 0;

              return (
                <g key={`${point.label}-${index}`}>
                  {previous && <line x1={prevX} y1={prevY} x2={x} y2={y} className="mk-chart-line" />}
                  <circle cx={x} cy={y} r="4.5" className="mk-chart-dot" />
                  <text x={x} y={y - 10} textAnchor="middle" className="mk-chart-val">
                    {point.value}
                  </text>
                  <text x={x} y={176} textAnchor="middle" className="mk-chart-label">
                    {point.label.slice(0, 12)}
                  </text>
                </g>
              );
            })}
          </svg>
          <figcaption className="mk-chart-summary" aria-label="Chart values summary">
            {points.map((point, index) => (
              <span key={`${point.label}-${index}`} className="mk-chart-pill">
                <span>{point.label}:</span>
                <strong>{point.value}</strong>
              </span>
            ))}
          </figcaption>
        </figure>
      ) : (
        <EmptyState text="No chart data" />
      )}
    </section>
  );
});

const MermaidCard = memo(function MermaidCard({
  artifact,
  onCanvas,
  onFullscreen,
}: {
  artifact: Artifact;
  onCanvas: (artifact: Artifact) => void;
  onFullscreen?: (artifact: Artifact) => void;
}) {
  const [svg, setSvg] = useState('');
  const [error, setError] = useState('');
  const [source, setSource] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [themeMode, setThemeMode] = useState<'dark' | 'light'>(() =>
    typeof document !== 'undefined' && document.documentElement.dataset.theme === 'light'
      ? 'light'
      : 'dark',
  );

  useEffect(() => {
    if (typeof MutationObserver === 'undefined') return undefined;
    const observer = new MutationObserver(() => {
      setThemeMode(document.documentElement.dataset.theme === 'light' ? 'light' : 'dark');
    });
    observer.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ['data-theme'],
    });
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    let active = true;
    setError('');
    setSvg('');
    import('mermaid')
      .then(async ({ default: mermaid }) => {
        mermaid.initialize({
          startOnLoad: false,
          securityLevel: 'strict',
          theme: themeMode === 'light' ? 'neutral' : 'dark',
        });
        try {
          const renderId = `makima_${artifact.id.replace(/\W/g, '')}_${attempt}_${themeMode}`;
          const result = await mermaid.render(renderId, artifact.content ?? '');
          if (active) setSvg(result.svg);
        } catch (exception) {
          if (active) setError(String(exception));
        }
      })
      .catch((exception) => {
        if (active) setError(String(exception));
      });
    return () => {
      active = false;
    };
  }, [artifact.id, artifact.content, attempt, themeMode]);

  return (
    <section className="mk-artifact-card">
      <header className="mk-artifact-head">
        <div className="mk-artifact-title">
          <LayoutDashboard size={15} className="mk-accent-icon shrink-0" aria-hidden="true" />
          <span className="truncate">{artifact.title ?? 'Diagram'}</span>
        </div>
        <div className="mk-artifact-actions">
          <Button onClick={() => setSource((value) => !value)}>
            {source ? 'Preview' : 'Source'}
          </Button>
          <ArtifactActions artifact={artifact} onCanvas={onCanvas} onFullscreen={onFullscreen} />
        </div>
      </header>
      {source ? (
        <pre className="mk-source-box">{artifact.content}</pre>
      ) : error ? (
        <div className="mk-artifact-error" role="alert">
          <strong>Diagram syntax error</strong>
          <small>{error}</small>
          <Button onClick={() => setAttempt((value) => value + 1)}>
            <RefreshCw size={13} aria-hidden="true" />
            <span>Retry</span>
          </Button>
        </div>
      ) : (
        <div
          className="mk-diagram-stage"
          dangerouslySetInnerHTML={{ __html: sanitizeArtifactHtml(svg, 'svg') }}
        />
      )}
    </section>
  );
});

const MediaCard = memo(function MediaCard({
  artifact,
  onCanvas,
  onFullscreen,
}: {
  artifact: Artifact;
  onCanvas: (artifact: Artifact) => void;
  onFullscreen?: (artifact: Artifact) => void;
}) {
  const [failed, setFailed] = useState(false);
  const src = useMemo(
    () => safeArtifactUrl(artifact.url ?? artifact.content, artifact.kind),
    [artifact.url, artifact.content, artifact.kind],
  );
  const unavailable = !src || failed;

  return (
    <section className="mk-artifact-card">
      <header className="mk-artifact-head">
        <div className="mk-artifact-title">
          {artifact.kind === 'image' ? (
            <ImageIcon size={15} className="mk-accent-icon shrink-0" aria-hidden="true" />
          ) : artifact.kind === 'video' ? (
            <Video size={15} className="mk-accent-icon shrink-0" aria-hidden="true" />
          ) : (
            <AudioLines size={15} className="mk-accent-icon shrink-0" aria-hidden="true" />
          )}
          <span className="truncate">{artifact.title ?? artifact.kind}</span>
        </div>
        <ArtifactActions artifact={artifact} onCanvas={onCanvas} onFullscreen={onFullscreen} />
      </header>
      <div className={`mk-media-stage ${unavailable ? 'is-failed' : ''}`}>
        {unavailable ? (
          <EmptyState
            text={failed ? 'Media failed to load' : 'Media URL blocked for safety'}
            action={
              failed ? (
                <Button onClick={() => setFailed(false)}>
                  <RefreshCw size={13} aria-hidden="true" />
                  <span>Retry</span>
                </Button>
              ) : undefined
            }
          />
        ) : artifact.kind === 'image' ? (
          <img
            src={src}
            alt={String(artifact.metadata?.alt ?? artifact.title ?? 'Makima image')}
            onError={() => setFailed(true)}
          />
        ) : artifact.kind === 'video' ? (
          <video src={src} controls onError={() => setFailed(true)} />
        ) : (
          <audio src={src} controls onError={() => setFailed(true)} />
        )}
      </div>
    </section>
  );
});

const DocumentCard = memo(function DocumentCard({
  artifact,
  onCanvas,
  onFullscreen,
}: {
  artifact: Artifact;
  onCanvas: (artifact: Artifact) => void;
  onFullscreen?: (artifact: Artifact) => void;
}) {
  const [previewOpen, setPreviewOpen] = useState(true);
  const ext =
    (artifact.metadata?.extension as string) ||
    artifact.title?.slice(artifact.title.lastIndexOf('.')).toLowerCase() ||
    '';
  const isPdf =
    artifact.kind === 'pdf' || ext === '.pdf' || artifact.mime_type === 'application/pdf';
  const url = useMemo(() => safeArtifactUrl(artifact.url, artifact.kind), [artifact.url, artifact.kind]);
  const fileName = artifact.title || (artifact.metadata?.file_name as string) || 'Document';
  const sizeBytes = Number(artifact.metadata?.size_bytes || 0);
  const sizeStr =
    sizeBytes > 1024 * 1024
      ? `${(sizeBytes / (1024 * 1024)).toFixed(1)} MB`
      : sizeBytes > 0
        ? `${(sizeBytes / 1024).toFixed(1)} KB`
        : '';

  return (
    <section className="mk-artifact-card">
      <header className="mk-artifact-head">
        <div className="mk-artifact-title">
          <FileText size={15} className="mk-accent-icon shrink-0" aria-hidden="true" />
          <span className="truncate font-semibold">{fileName}</span>
          {ext && <span className="mk-chip-mini uppercase">{ext.replace('.', '')}</span>}
          {sizeStr && <span className="mk-mono-meta">{sizeStr}</span>}
        </div>
        <div className="mk-artifact-actions">
          <Button
            onClick={() => setPreviewOpen(!previewOpen)}
            title={previewOpen ? 'Hide preview' : 'Show preview'}
            aria-label={previewOpen ? 'Hide preview' : 'Show preview'}
            aria-expanded={previewOpen}
          >
            {previewOpen ? <EyeOff size={13} aria-hidden="true" /> : <Eye size={13} aria-hidden="true" />}
            <span>{previewOpen ? 'Hide' : 'Preview'}</span>
          </Button>
          {url && (
            <Button
              onClick={() => window.open(url, '_blank', 'noopener,noreferrer')}
              title="Open document in new tab"
              aria-label="Open document in new tab"
            >
              <ExternalLink size={13} aria-hidden="true" />
            </Button>
          )}
          <ArtifactActions artifact={artifact} onCanvas={onCanvas} onFullscreen={onFullscreen} />
        </div>
      </header>

      {previewOpen && (
        <div className="mk-doc-stage">
          {isPdf && url ? (
            <iframe src={url} title={fileName} className="mk-doc-frame" />
          ) : artifact.content ? (
            <div className="mk-code-scroll">
              <pre>
                <code>{artifact.content}</code>
              </pre>
            </div>
          ) : (
            <div className="mk-doc-fallback">
              <FileText size={24} className="mk-muted-icon" aria-hidden="true" />
              <div>Document available in workspace</div>
              <code>{String(artifact.metadata?.file_path || fileName)}</code>
              {url && (
                <Button
                  className="is-primary"
                  onClick={() => window.open(url, '_blank', 'noopener,noreferrer')}
                >
                  <ExternalLink size={13} aria-hidden="true" />
                  <span>Open document</span>
                </Button>
              )}
            </div>
          )}
        </div>
      )}
    </section>
  );
});

export const ArtifactCard = memo(function ArtifactCard({
  artifact,
  onCanvas,
  onFullscreen,
}: {
  artifact: Artifact;
  onCanvas: (artifact: Artifact) => void;
  onFullscreen?: (artifact: Artifact) => void;
}) {
  if (artifact.kind === 'pdf' || artifact.kind === 'document') {
    return <DocumentCard artifact={artifact} onCanvas={onCanvas} onFullscreen={onFullscreen} />;
  }
  if (artifact.kind === 'code' || artifact.kind === 'diff' || artifact.kind === 'log') {
    return <CodeCard artifact={artifact} onCanvas={onCanvas} onFullscreen={onFullscreen} />;
  }
  if (artifact.kind === 'table') {
    return <TableCard artifact={artifact} onCanvas={onCanvas} onFullscreen={onFullscreen} />;
  }
  if (artifact.kind === 'chart') {
    return <ChartCard artifact={artifact} onCanvas={onCanvas} onFullscreen={onFullscreen} />;
  }
  if (artifact.kind === 'diagram') {
    return <MermaidCard artifact={artifact} onCanvas={onCanvas} onFullscreen={onFullscreen} />;
  }
  if (artifact.kind === 'image' || artifact.kind === 'video' || artifact.kind === 'audio') {
    return <MediaCard artifact={artifact} onCanvas={onCanvas} onFullscreen={onFullscreen} />;
  }
  if (artifact.kind === 'html') {
    return (
      <section className="mk-artifact-card">
        <header className="mk-artifact-head">
          <div className="mk-artifact-title">
            <FileText size={15} className="mk-accent-icon shrink-0" aria-hidden="true" />
            <span className="truncate">{artifact.title ?? 'HTML preview'}</span>
          </div>
          <ArtifactActions artifact={artifact} onCanvas={onCanvas} onFullscreen={onFullscreen} />
        </header>
        <iframe
          className="mk-html-frame"
          title={artifact.title ?? 'HTML preview'}
          sandbox=""
          srcDoc={sanitizeArtifactHtml(artifact.content ?? '', 'html')}
        />
      </section>
    );
  }
  return (
    <section className="mk-artifact-card">
      <header className="mk-artifact-head">
        <div className="mk-artifact-title">
          <FileJson size={15} className="mk-accent-icon shrink-0" aria-hidden="true" />
          <span className="truncate">{artifact.title ?? artifact.kind}</span>
        </div>
        <ArtifactActions artifact={artifact} onCanvas={onCanvas} onFullscreen={onFullscreen} />
      </header>
      <pre className="mk-source-box">{artifactText(artifact)}</pre>
    </section>
  );
});

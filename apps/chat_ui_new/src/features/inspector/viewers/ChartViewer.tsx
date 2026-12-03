import { useState } from 'react';
import { BarChart2, LineChart, Table as TableIcon } from 'lucide-react';
import type { Artifact } from '../../../protocol/types';
import { type ChartDataPoint, extractChartPoints } from './chartData';
import { TableViewer } from './TableViewer';

interface ChartViewerProps {
  artifact: Artifact;
}

export function ChartViewer({ artifact }: ChartViewerProps) {
  const [chartType, setChartType] = useState<'bar' | 'line' | 'table'>('bar');

  let points: ChartDataPoint[] | null = null;
  try {
    points = extractChartPoints(artifact.data);
    if (!points && artifact.content) {
      points = extractChartPoints(JSON.parse(artifact.content));
    }
  } catch {
    points = null;
  }

  if (!points || points.length === 0 || chartType === 'table') {
    return (
      <div className="flex h-full min-h-0 flex-col">
        {points && points.length > 0 && (
          <div className="flex items-center gap-1 border-b border-line bg-panel p-2" role="group" aria-label="Chart display mode">
            <button
              type="button"
              aria-pressed={chartType === 'bar'}
              onClick={() => setChartType('bar')}
              className="flex items-center gap-1 rounded px-2 py-1 text-xs text-ink-dim hover:bg-raised hover:text-ink cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
            >
              <BarChart2 className="h-3.5 w-3.5" /> Bar
            </button>
            <button
              type="button"
              aria-pressed={chartType === 'line'}
              onClick={() => setChartType('line')}
              className="flex items-center gap-1 rounded px-2 py-1 text-xs text-ink-dim hover:bg-raised hover:text-ink cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
            >
              <LineChart className="h-3.5 w-3.5" /> Line
            </button>
            <button type="button" aria-pressed="true" onClick={() => setChartType('table')} className="cursor-pointer rounded bg-raised px-2 py-1 text-xs font-semibold text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent">
              <TableIcon className="inline h-3.5 w-3.5 mr-1" /> Table
            </button>
          </div>
        )}
        <div className="min-h-0 flex-1">
          <TableViewer artifact={artifact} />
        </div>
      </div>
    );
  }

  const values = points.map((p) => p.value);
  const maxVal = Math.max(...values, 1);
  const minVal = Math.min(...values, 0);
  const range = maxVal - minVal || 1;

  const svgW = 600;
  const svgH = 320;
  const padLeft = 50;
  const padRight = 30;
  const padTop = 30;
  const padBottom = 50;
  const innerW = svgW - padLeft - padRight;
  const innerH = svgH - padTop - padBottom;

  return (
    <div className="flex h-full min-h-0 flex-col bg-canvas">
      <div className="flex items-center justify-between border-b border-line bg-panel px-3 py-2 text-xs">
        <div className="flex items-center gap-1" role="group" aria-label="Chart display mode">
          <button
            type="button"
            aria-pressed={chartType === 'bar'}
            onClick={() => setChartType('bar')}
            className={`flex items-center gap-1 rounded px-2.5 py-1 cursor-pointer ${
              chartType === 'bar' ? 'bg-raised text-ink font-semibold' : 'text-ink-dim hover:bg-raised'
            }`}
          >
            <BarChart2 className="h-3.5 w-3.5" /> Bar
          </button>
          <button
            type="button"
            aria-pressed={chartType === 'line'}
            onClick={() => setChartType('line')}
            className={`flex items-center gap-1 rounded px-2.5 py-1 cursor-pointer ${
              chartType === 'line' ? 'bg-raised text-ink font-semibold' : 'text-ink-dim hover:bg-raised'
            }`}
          >
            <LineChart className="h-3.5 w-3.5" /> Line
          </button>
          <button
            type="button"
            aria-pressed={false}
            onClick={() => setChartType('table')}
            className="flex items-center gap-1 rounded px-2.5 py-1 text-ink-dim hover:bg-raised cursor-pointer"
          >
            <TableIcon className="h-3.5 w-3.5" /> Table
          </button>
        </div>
        <span className="text-ink-dim">{points.length} data points</span>
      </div>

      <div className="flex min-h-0 flex-1 items-center justify-center p-4 overflow-auto">
        <svg
          viewBox={`0 0 ${svgW} ${svgH}`}
          className="h-full max-h-[450px] w-full max-w-[700px] select-none text-ink"
        >
          <line
            x1={padLeft}
            y1={padTop + innerH}
            x2={padLeft + innerW}
            y2={padTop + innerH}
            stroke="currentColor"
            strokeOpacity="0.3"
            strokeWidth="1"
          />
          <line
            x1={padLeft}
            y1={padTop}
            x2={padLeft}
            y2={padTop + innerH}
            stroke="currentColor"
            strokeOpacity="0.3"
            strokeWidth="1"
          />

          {[0, 0.5, 1].map((pct, i) => {
            const val = minVal + range * pct;
            const y = padTop + innerH - pct * innerH;
            return (
              <g key={i}>
                <line
                  x1={padLeft}
                  y1={y}
                  x2={padLeft + innerW}
                  y2={y}
                  stroke="currentColor"
                  strokeOpacity="0.1"
                  strokeDasharray="4 4"
                />
                <text
                  x={padLeft - 8}
                  y={y + 4}
                  textAnchor="end"
                  fontSize="10"
                  fill="currentColor"
                  fillOpacity="0.6"
                >
                  {val.toFixed(0)}
                </text>
              </g>
            );
          })}

          {chartType === 'bar' &&
            points.map((p, idx) => {
              const barCount = points.length;
              const slotW = innerW / barCount;
              const barW = Math.max(Math.min(slotW * 0.7, 40), 6);
              const x = padLeft + idx * slotW + (slotW - barW) / 2;
              const barH = ((p.value - minVal) / range) * innerH;
              const y = padTop + innerH - barH;

              return (
                <g key={idx}>
                  <rect
                    x={x}
                    y={y}
                    width={barW}
                    height={Math.max(barH, 2)}
                    rx="3"
                    className="fill-accent transition-all hover:opacity-80"
                  />
                  <text
                    x={x + barW / 2}
                    y={padTop + innerH + 16}
                    textAnchor="middle"
                    fontSize="10"
                    fill="currentColor"
                    fillOpacity="0.7"
                  >
                    {p.label.length > 8 ? p.label.slice(0, 7) + '…' : p.label}
                  </text>
                </g>
              );
            })}

          {chartType === 'line' && (
            <>
              <polyline
                fill="none"
                stroke="currentColor"
                className="text-accent"
                strokeWidth="2.5"
                points={points
                  .map((p, idx) => {
                    const step = innerW / Math.max(points.length - 1, 1);
                    const x = padLeft + idx * step;
                    const y = padTop + innerH - ((p.value - minVal) / range) * innerH;
                    return `${x},${y}`;
                  })
                  .join(' ')}
              />
              {points.map((p, idx) => {
                const step = innerW / Math.max(points.length - 1, 1);
                const x = padLeft + idx * step;
                const y = padTop + innerH - ((p.value - minVal) / range) * innerH;
                return (
                  <g key={idx}>
                    <circle cx={x} cy={y} r="4" className="fill-accent stroke-panel" strokeWidth="2" />
                    <text
                      x={x}
                      y={padTop + innerH + 16}
                      textAnchor="middle"
                      fontSize="10"
                      fill="currentColor"
                      fillOpacity="0.7"
                    >
                      {p.label.length > 8 ? p.label.slice(0, 7) + '…' : p.label}
                    </text>
                  </g>
                );
              })}
            </>
          )}
        </svg>
      </div>
    </div>
  );
}

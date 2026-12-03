import { useMemo, useState } from 'react';
import { ArrowUpDown, Search } from 'lucide-react';
import type { Artifact } from '../../../protocol/types';

interface TableViewerProps {
  artifact: Artifact;
}

interface ParsedTable {
  headers: string[];
  rows: string[][];
}

function parseMarkdownTable(md: string): ParsedTable | null {
  const lines = md
    .split('\n')
    .map((l) => l.trim())
    .filter((l) => l.startsWith('|') && l.endsWith('|'));
  if (lines.length < 2) return null;

  const parseRow = (line: string) =>
    line
      .slice(1, -1)
      .split('|')
      .map((c) => c.trim());

  const firstLine = lines[0] ?? '';
  const headers = parseRow(firstLine);
  const dataRows = lines.slice(2).map(parseRow);

  return { headers, rows: dataRows };
}

function parseDataOrContent(artifact: Artifact): ParsedTable {
  if (Array.isArray(artifact.data) && artifact.data.length > 0) {
    const first = artifact.data[0];
    if (typeof first === 'object' && first !== null && !Array.isArray(first)) {
      const headers = Object.keys(first);
      const rows = (artifact.data as Record<string, unknown>[]).map((item) =>
        headers.map((h) => String(item[h] ?? '')),
      );
      return { headers, rows };
    }
    if (Array.isArray(first)) {
      const rowsOnly: string[][] = [];
      for (const r of artifact.data) {
        if (Array.isArray(r)) rowsOnly.push(r.map(String));
      }
      const headers = rowsOnly[0] ?? [];
      return { headers, rows: rowsOnly.slice(1) };
    }
  }

  if (artifact.content) {
    const md = parseMarkdownTable(artifact.content);
    if (md) return md;

    const lines = artifact.content
      .split('\n')
      .map((l) => l.trim())
      .filter(Boolean);
    if (lines.length > 1) {
      const firstCsv = lines[0] ?? '';
      const headers = firstCsv.split(',').map((c) => c.trim());
      const rows = lines.slice(1).map((l) => l.split(',').map((c) => c.trim()));
      return { headers, rows };
    }
  }

  return { headers: ['Value'], rows: [[String(artifact.data ?? artifact.content ?? 'No tabular data')]] };
}

export function TableViewer({ artifact }: TableViewerProps) {
  const { headers, rows } = useMemo(() => parseDataOrContent(artifact), [artifact]);
  const [sortCol, setSortCol] = useState<number | null>(null);
  const [sortAsc, setSortAsc] = useState<boolean>(true);
  const [search, setSearch] = useState<string>('');

  const filteredAndSortedRows = useMemo(() => {
    let result = rows;
    if (search.trim()) {
      const q = search.toLowerCase();
      result = result.filter((row) => row.some((cell) => cell.toLowerCase().includes(q)));
    }
    if (sortCol !== null) {
      result = [...result].sort((a, b) => {
        const valA = a[sortCol] ?? '';
        const valB = b[sortCol] ?? '';
        const trimA = valA.trim();
        const trimB = valB.trim();
        if (trimA !== '' && trimB !== '') {
          const numA = Number(trimA);
          const numB = Number(trimB);
          if (!Number.isNaN(numA) && !Number.isNaN(numB)) {
            return sortAsc ? numA - numB : numB - numA;
          }
        }
        return sortAsc ? valA.localeCompare(valB) : valB.localeCompare(valA);
      });
    }
    return result;
  }, [rows, search, sortCol, sortAsc]);

  const toggleSort = (colIdx: number) => {
    if (sortCol === colIdx) {
      if (sortAsc) {
        setSortAsc(false);
      } else {
        setSortCol(null);
        setSortAsc(true);
      }
    } else {
      setSortCol(colIdx);
      setSortAsc(true);
    }
  };

  return (
    <div className="flex h-full min-h-0 flex-col bg-canvas">
      <div className="flex items-center justify-between border-b border-line bg-panel px-3 py-2 text-xs">
        <div className="relative w-64 max-w-full">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-dim" />
          <input
            type="text"
            aria-label="Search table rows"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search table rows..."
            className="h-7 w-full rounded border border-line bg-canvas pl-8 pr-2 text-xs text-ink placeholder:text-ink-dim focus:border-accent focus:outline-none"
          />
        </div>
        <span className="text-ink-dim">
          {filteredAndSortedRows.length} of {rows.length} rows
        </span>
      </div>

      <div className="min-h-0 flex-1 overflow-auto">
        <table className="w-full border-collapse text-left text-xs">
          <thead className="sticky top-0 z-10 bg-raised border-b border-line shadow-sm">
            <tr>
              {headers.map((h, idx) => (
                <th
                  key={idx}
                  aria-sort={
                    sortCol === idx ? (sortAsc ? 'ascending' : 'descending') : 'none'
                  }
                  className="p-0 font-semibold text-ink"
                >
                  <button
                    type="button"
                    onClick={() => toggleSort(idx)}
                    className="flex w-full cursor-pointer select-none items-center gap-1.5 px-3 py-2 text-left hover:bg-overlay"
                  >
                    <span>{h}</span>
                    <ArrowUpDown
                      className={`h-3 w-3 ${sortCol === idx ? 'text-accent' : 'text-ink-dim opacity-50'}`}
                    />
                  </button>
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {filteredAndSortedRows.map((row, rIdx) => (
              <tr key={rIdx} className="hover:bg-raised/50">
                {row.map((cell, cIdx) => (
                  <td key={cIdx} className="px-3 py-2 text-ink whitespace-pre-wrap">
                    {cell}
                  </td>
                ))}
              </tr>
            ))}
            {filteredAndSortedRows.length === 0 && (
              <tr>
                <td colSpan={headers.length || 1} className="p-6 text-center text-ink-dim">
                  No matching rows found.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}

// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import type { Artifact } from '../../../protocol/types';
import { ChartViewer } from '../viewers/ChartViewer';

afterEach(() => {
  cleanup();
});

describe('ChartViewer', () => {
  it('renders SVG chart for valid numeric data array (AC 3)', () => {
    const chartArt: Artifact = {
      id: 'art-chart-1',
      kind: 'chart',
      title: 'Monthly Revenue',
      data: [
        { label: 'Jan', value: 100 },
        { label: 'Feb', value: 150 },
        { label: 'Mar', value: 200 },
      ],
    };

    const { container } = render(<ChartViewer artifact={chartArt} />);
    const svg = container.querySelector('svg');
    expect(svg).not.toBeNull();
    expect(screen.getByText(/3 data points/i)).not.toBeNull();
  });

  it('falls back gracefully to TableViewer when data shape is unknown or bad (AC 3)', () => {
    const badDataArt: Artifact = {
      id: 'art-chart-bad',
      kind: 'chart',
      title: 'Unparseable Chart',
      data: { invalidKey: 'unsupported string data instead of series' },
    };

    expect(() => {
      const { container } = render(<ChartViewer artifact={badDataArt} />);
      const table = container.querySelector('table');
      expect(table).not.toBeNull();
    }).not.toThrow();
  });

  it('never throws on null, undefined, or corrupt JSON content', () => {
    const corruptArt: Artifact = {
      id: 'art-chart-corrupt',
      kind: 'chart',
      title: 'Corrupt',
      content: '{ unclosed json syntax: 123',
    };

    expect(() => {
      const { container } = render(<ChartViewer artifact={corruptArt} />);
      const table = container.querySelector('table');
      expect(table).not.toBeNull();
    }).not.toThrow();
  });
});

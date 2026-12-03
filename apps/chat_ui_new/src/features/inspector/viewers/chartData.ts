export interface ChartDataPoint {
  label: string;
  value: number;
}

export function extractChartPoints(data: unknown): ChartDataPoint[] | null {
  if (!data) return null;

  try {
    if (Array.isArray(data) && data.length > 0) {
      const points: ChartDataPoint[] = [];
      for (const item of data) {
        if (typeof item === 'number') {
          points.push({ label: String(points.length + 1), value: item });
        } else if (typeof item === 'object' && item !== null) {
          const obj = item as Record<string, unknown>;
          const label = String(obj.label ?? obj.name ?? obj.x ?? points.length + 1);
          const rawVal = obj.value ?? obj.y ?? obj.count ?? obj.val;
          const num = Number(rawVal);
          if (!Number.isNaN(num)) {
            points.push({ label, value: num });
          }
        }
      }
      return points.length > 0 ? points : null;
    }

    if (typeof data === 'object' && data !== null) {
      const obj = data as Record<string, unknown>;
      if (Array.isArray(obj.labels) && Array.isArray(obj.values) && obj.values.length > 0) {
        const points: ChartDataPoint[] = [];
        for (let i = 0; i < obj.values.length; i++) {
          const num = Number(obj.values[i]);
          if (!Number.isNaN(num)) {
            points.push({
              label: String(obj.labels[i] ?? i + 1),
              value: num,
            });
          }
        }
        return points.length > 0 ? points : null;
      }
    }
  } catch {
    return null;
  }

  return null;
}

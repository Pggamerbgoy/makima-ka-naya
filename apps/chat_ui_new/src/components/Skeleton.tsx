/**
 * Skeleton — animated placeholder for loading states.
 *
 * Props:
 *   className — additional Tailwind classes
 *   width     — optional CSS width value (e.g. '120px', '60%')
 *   height    — optional CSS height value (e.g. '1rem', '16px')
 *
 * Also exports SkeletonText for multi-line text placeholders.
 */
import clsx from 'clsx';

export interface SkeletonProps {
  className?: string;
  width?: string;
  height?: string;
}

export function Skeleton({ className, width, height }: SkeletonProps) {
  return (
    <div
      className={clsx('animate-pulse rounded-sm bg-line', className)}
      style={{ width, height }}
      aria-hidden="true"
    />
  );
}

/** Multi-line text skeleton with varying widths to mimic real text. */
export function SkeletonText({ lines = 3 }: { lines?: number }) {
  // Widths cycle through these values to look natural
  const widths = ['100%', '85%', '70%', '90%', '60%'];
  return (
    <div className="flex flex-col gap-2" aria-hidden="true">
      {Array.from({ length: lines }, (_, i) => (
        <Skeleton key={i} width={widths[i % widths.length]} height="0.875rem" />
      ))}
    </div>
  );
}

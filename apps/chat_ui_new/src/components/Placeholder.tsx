import type { ReactNode } from 'react';

/** Temporary scaffold block. Replace each usage with the real feature (see UI_SPEC.md section 5). */
export function Placeholder({ title, note, children }: { title: string; note: string; children?: ReactNode }) {
  return (
    <section className="flex h-full min-h-0 flex-col gap-2 p-4" aria-label={title}>
      <h2 className="text-sm font-semibold text-ink">{title}</h2>
      <p className="text-ink-dim">{note}</p>
      {children}
    </section>
  );
}

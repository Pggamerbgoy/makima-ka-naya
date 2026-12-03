/**
 * Hook for async operations with loading, error, data states, retry, and abort on unmount.
 * Spec: UI_SPEC.md 4.5.
 */
import { useCallback, useEffect, useState } from 'react';

export interface AsyncState<T> {
  data: T | null;
  loading: boolean;
  error: string | null;
}

export function useAsync<T>(
  fn: (signal: AbortSignal) => Promise<T>,
  deps: unknown[],
): AsyncState<T> & { retry: () => void } {
  const [state, setState] = useState<AsyncState<T>>({ data: null, loading: true, error: null });
  const [retryCount, setRetryCount] = useState(0);

  // eslint-disable-next-line react-hooks/exhaustive-deps
  const execute = useCallback(fn, deps);

  useEffect(() => {
    const controller = new AbortController();
    setState((s) => ({ ...s, loading: true, error: null }));

    execute(controller.signal)
      .then((data) => {
        if (!controller.signal.aborted) setState({ data, loading: false, error: null });
      })
      .catch((err: unknown) => {
        if (!controller.signal.aborted) {
          const msg = err instanceof Error ? err.message : String(err);
          setState((s) => ({ ...s, loading: false, error: msg }));
        }
      });

    return () => controller.abort();
  }, [execute, retryCount]);

  const retry = useCallback(() => {
    setRetryCount((c) => c + 1);
  }, []);

  return { ...state, retry };
}

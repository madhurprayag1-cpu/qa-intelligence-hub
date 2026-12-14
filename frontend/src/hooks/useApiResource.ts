import { useCallback, useEffect, useRef, useState } from "react";

export interface ApiResource<T> {
  /** Result of the newest finished request, or undefined while none succeeded. */
  data: T | undefined;
  /** Error of the newest finished request; never an abort. */
  error: Error | null;
  /** True while the request for the current key is in flight. */
  loading: boolean;
  /** Runs the request again for the same key. */
  reload: () => void;
}

interface Settled<T> {
  id: string;
  data: T | undefined;
  error: Error | null;
}

/**
 * Loads data for a view and guards against stale responses: when `key`
 * changes (new filter, new selection) or the view unmounts, the previous
 * request is aborted and its result ignored, so an older answer can never
 * overwrite a newer one. Pass `key = null` to load nothing.
 */
export function useApiResource<T>(
  key: string | null,
  load: (signal: AbortSignal) => Promise<T>,
  onSuccess?: (data: T) => void,
): ApiResource<T> {
  const [reloadToken, setReloadToken] = useState(0);
  const [settled, setSettled] = useState<Settled<T>>({ id: "", data: undefined, error: null });
  const loadRef = useRef(load);
  const onSuccessRef = useRef(onSuccess);

  useEffect(() => {
    loadRef.current = load;
    onSuccessRef.current = onSuccess;
  });

  const requestId = key === null ? null : `${reloadToken}:${key}`;

  useEffect(() => {
    if (requestId === null) return;
    const controller = new AbortController();
    loadRef.current(controller.signal).then(
      (data) => {
        if (controller.signal.aborted) return;
        setSettled({ id: requestId, data, error: null });
        onSuccessRef.current?.(data);
      },
      (err: unknown) => {
        if (controller.signal.aborted) return;
        setSettled({ id: requestId, data: undefined, error: err instanceof Error ? err : new Error(String(err)) });
      },
    );
    return () => controller.abort();
  }, [requestId]);

  const reload = useCallback(() => setReloadToken((token) => token + 1), []);
  const current = requestId !== null && settled.id === requestId;

  return {
    data: current ? settled.data : undefined,
    error: current ? settled.error : null,
    loading: requestId !== null && !current,
    reload,
  };
}

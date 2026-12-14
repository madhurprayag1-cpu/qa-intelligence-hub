import { useCallback, useEffect, useRef } from "react";
import { ApiError } from "../api";

/**
 * Returns `run(fn)`: each call aborts the previous request started through the
 * same `run`, and a superseded call rejects with an "aborted" ApiError instead
 * of resolving. So a slow, older response can never overwrite a newer one.
 * Pending requests are aborted when the component unmounts.
 */
export function useLatestRequest(): <T>(fn: (signal: AbortSignal) => Promise<T>) => Promise<T> {
  const controllerRef = useRef<AbortController | null>(null);

  useEffect(() => () => controllerRef.current?.abort(), []);

  return useCallback(<T,>(fn: (signal: AbortSignal) => Promise<T>): Promise<T> => {
    controllerRef.current?.abort();
    const controller = new AbortController();
    controllerRef.current = controller;
    const superseded = () => new ApiError("aborted", "Request was superseded by a newer one.");
    return fn(controller.signal).then(
      (value) => {
        if (controller.signal.aborted) throw superseded();
        return value;
      },
      (err: unknown) => {
        if (controller.signal.aborted) throw superseded();
        throw err;
      },
    );
  }, []);
}

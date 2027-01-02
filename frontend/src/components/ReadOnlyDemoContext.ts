import { createContext, useContext } from "react";

/** Tooltip on every write action that the read-only public demo switches off. */
export const READ_ONLY_DEMO_TITLE = "Disabled in the read-only public demo";

/**
 * True when the backend runs as the read-only public demo (health reports
 * `public_demo_read_only`). The app shell provides it once; every view reads
 * it so all write actions are disabled with the same explanation. The shell
 * fails safe: it provides `true` until /health answers (and when the check
 * fails), so write actions are never briefly enabled on the public demo.
 * The `false` default only applies to a view rendered without the shell.
 */
export const ReadOnlyDemoContext = createContext<boolean>(false);
ReadOnlyDemoContext.displayName = "ReadOnlyDemoContext";

/**
 * Whether the read-only public demo is on. An explicit `override` (a view's
 * own `readOnlyDemo` prop) wins over the context, so a view can still be
 * rendered on its own in tests or stories.
 */
export function useReadOnlyDemo(override?: boolean): boolean {
  const fromContext = useContext(ReadOnlyDemoContext);
  return override ?? fromContext;
}

/**
 * Props for a button or input that saves data: disabled while `busy` or in the
 * read-only demo, with the shared tooltip explaining why.
 */
export function writeActionProps(readOnlyDemo: boolean, busy = false): { disabled: boolean; title: string | undefined } {
  return {
    disabled: busy || readOnlyDemo,
    title: readOnlyDemo ? READ_ONLY_DEMO_TITLE : undefined,
  };
}

/**
 * True on the confirmed read-only public site, where a domain's main journey
 * completes as a browser-only demo (nothing is sent to or saved by the server).
 * The shell provides it; the `false` default keeps every view on the real API.
 */
export const DemoWritesContext = createContext<boolean>(false);
DemoWritesContext.displayName = "DemoWritesContext";

export function useDemoWrites(): boolean {
  return useContext(DemoWritesContext);
}

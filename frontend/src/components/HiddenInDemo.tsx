import type { ReactNode } from "react";
import { StatusBanner } from "./SectionBanners";

/** Calm notice shown in place of records that the read-only public demo hides on purpose. */
export function HiddenInDemoNotice({ children, testId }: { children: ReactNode; testId: string }) {
  return (
    <StatusBanner tone="info" testId={testId} fade={false}>
      <strong>Hidden in the public demo.</strong> {children}
    </StatusBanner>
  );
}

/** One line under a defect switch that says why it is off in the read-only public demo. */
export function DefectSwitchOffNote({ id }: { id: string }) {
  return (
    <p id={id} style={{ fontSize: "12px", marginTop: "6px", color: "var(--text-secondary)" }} data-testid={id}>
      Off in the public demo: the server ignores defect switches there. They work in a local copy.
    </p>
  );
}

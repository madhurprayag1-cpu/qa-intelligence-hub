import type { ReactNode } from "react";
import { PUBLIC_DEMO_FRIENDLY_MESSAGE } from "../api";

export type StatusTone = "danger" | "success" | "info" | "warning";
export type StatusRole = "alert" | "status";

const DEFAULT_ICON: Record<StatusTone, string> = {
  danger: "⚠️",
  success: "✅",
  info: "ℹ️",
  warning: "⚠️",
};

// Errors interrupt (alert); success, info and warning messages are announced
// politely (status). The role always follows the tone, so every banner of the
// same kind behaves the same for screen-reader users.
const ROLE_BY_TONE: Record<StatusTone, StatusRole> = {
  danger: "alert",
  success: "status",
  info: "status",
  warning: "status",
};

interface StatusBannerProps {
  tone: StatusTone;
  children: ReactNode;
  testId?: string;
  /**
   * @deprecated Ignored: the live-region role follows `tone` (`alert` for
   * danger, `status` otherwise). Kept only so existing callers still compile.
   */
  liveRole?: StatusRole | "none";
  /** Decorative icon before the text (hidden from screen readers). `null` renders none. */
  icon?: string | null;
  /** Fade the banner in when it appears (default true). */
  fade?: boolean;
  className?: string;
}

/** One message banner (error, success, notice or warning) with the app's shared look. */
export function StatusBanner({ tone, children, testId, icon, fade = true, className }: StatusBannerProps) {
  const role = ROLE_BY_TONE[tone];
  const resolvedIcon = icon === undefined ? DEFAULT_ICON[tone] : icon;
  const classes = ["alert", `alert-${tone}`, fade ? "fade-in" : null, className].filter(Boolean).join(" ");
  return (
    <div className={classes} role={role} data-testid={testId}>
      {resolvedIcon && <span aria-hidden="true">{resolvedIcon}</span>}
      <span>{children}</span>
    </div>
  );
}

interface SectionBannersProps {
  error: string | null;
  successMsg: string | null;
  /** True where the read-only demo banner is already on screen, so the same notice is not shown twice. */
  readOnlyBannerShown: boolean;
}

/**
 * Error, read-only notice and success banners of one section. Each section
 * (booking flow, booking tracker, QA platform) owns its own messages, so one
 * section's action no longer overwrites another section's banner.
 */
export function SectionBanners({ error, successMsg, readOnlyBannerShown }: SectionBannersProps) {
  return (
    <>
      {error && error !== PUBLIC_DEMO_FRIENDLY_MESSAGE && (
        <StatusBanner tone="danger" testId="error-banner">
          {error}
        </StatusBanner>
      )}
      {error === PUBLIC_DEMO_FRIENDLY_MESSAGE && !readOnlyBannerShown && (
        <StatusBanner tone="info" testId="readonly-demo-notice">
          {error}
        </StatusBanner>
      )}
      {successMsg && !error && (
        <StatusBanner tone="success" testId="success-banner">
          {successMsg}
        </StatusBanner>
      )}
    </>
  );
}

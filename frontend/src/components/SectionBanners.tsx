import { PUBLIC_DEMO_FRIENDLY_MESSAGE } from "../api";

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
        <div className="alert alert-danger fade-in" role="alert" data-testid="error-banner">
          <span aria-hidden="true">⚠️</span>
          <span>{error}</span>
        </div>
      )}
      {error === PUBLIC_DEMO_FRIENDLY_MESSAGE && !readOnlyBannerShown && (
        <div className="alert alert-info fade-in" role="status" data-testid="readonly-demo-notice">
          <span aria-hidden="true">ℹ️</span>
          <span>{error}</span>
        </div>
      )}
      {successMsg && !error && (
        <div className="alert alert-success fade-in" data-testid="success-banner">
          <span aria-hidden="true">✅</span>
          <span>{successMsg}</span>
        </div>
      )}
    </>
  );
}

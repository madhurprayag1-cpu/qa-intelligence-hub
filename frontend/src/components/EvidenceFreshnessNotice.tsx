import { formatDateTime } from "../format";
import { shortSha } from "./evidenceFormat";
import "./EvidenceFreshnessNotice.css";

const REPO = "https://github.com/madhurprayag1-cpu/qa-intelligence-hub";
const DAY_MS = 24 * 60 * 60 * 1000;
/** Stored results older than this get the stronger warning. */
export const STALE_AFTER_DAYS = 7;
const SHA_PATTERN = /^[0-9a-f]{7,40}$/i;

export interface EvidenceFreshness {
  status: string;
  snapshot_commit_sha?: string | null;
  serving_commit_sha?: string | null;
  snapshot_timestamp?: string | null;
  message?: string;
  /** "published_for_revision": CI saved these results for the exact live commit. */
  source?: string | null;
}

function validSha(sha: string | null | undefined): string | null {
  return sha && SHA_PATTERN.test(sha) ? sha : null;
}

function ageInMs(
  timestamp: string | null | undefined,
  now: number,
): number | null {
  if (!timestamp) return null;
  const time = new Date(timestamp).getTime();
  return Number.isNaN(time) ? null : now - time;
}

/**
 * Says which commit the stored results are from and which one is live. The
 * two differ on purpose after every release (results are committed before the
 * release commit), so a known, recent difference is a calm note. An unknown
 * serving revision or old results get a stronger warning. Stored results are
 * never described as the live version's results.
 */
export function EvidenceFreshnessNotice({
  freshness,
  now,
}: {
  freshness: EvidenceFreshness;
  /** Current time in ms; the caller supplies it so rendering stays pure. */
  now: number;
}) {
  if (freshness.status === "CURRENT_REVISION") {
    // Only results that CI saved for the live commit may claim to match it.
    const matched =
      freshness.source === "published_for_revision" &&
      validSha(freshness.snapshot_commit_sha) !== null &&
      freshness.snapshot_commit_sha === freshness.serving_commit_sha;
    if (!matched) return null;
    return (
      <div className="efn-notice">
        <p
          className="efn-match"
          data-testid="evidence-freshness-match"
          role="status"
        >
          <strong>These results are for the live version</strong>, commit{" "}
          <code>{shortSha(freshness.serving_commit_sha)}</code>. CI saved them
          for this exact commit.
        </p>
      </div>
    );
  }
  const snapshotSha = validSha(freshness.snapshot_commit_sha);
  const servingSha = validSha(freshness.serving_commit_sha);
  const ageMs = ageInMs(freshness.snapshot_timestamp, now);
  const old = ageMs !== null && ageMs > STALE_AFTER_DAYS * DAY_MS;
  const age = ageMs === null ? null : Math.floor(ageMs / DAY_MS);
  const differs =
    freshness.status === "HISTORICAL_REVISION" ||
    freshness.status === "RECENT_REVISION";
  const unknown = !differs || !servingSha || !snapshotSha;
  const strong = unknown || old;
  const date = formatDateTime(freshness.snapshot_timestamp);
  const checksUrl = servingSha ? `${REPO}/commit/${servingSha}/checks` : null;

  let title: string;
  let body: string;
  if (unknown) {
    title = "Not known if these results are from the version that is live";
    body = !servingSha
      ? "The live version did not report its commit, so the stored results cannot be matched to it."
      : "The stored results do not record their commit, so they cannot be matched to the live version.";
  } else if (old) {
    title = "These stored results are old and are from an earlier version";
    body = `They are from ${age} days ago and do not describe the live version.`;
  } else {
    title = "These stored results are from a different version than the live one";
    body =
      "Test results are saved in the repository after CI runs, so they belong to an earlier commit than the version that is live. They are not the live version's own results.";
  }

  return (
    <div className="efn-notice">
      <div
        className={`card efn-box${strong ? "" : " efn-calm"}`}
        data-testid="evidence-freshness-warning"
        data-tone={strong ? "warning" : "info"}
        role="status"
      >
        <strong className={strong ? "efn-title-warning" : undefined}>
          {title}
        </strong>
        <p className="efn-message">{body}</p>
        <ul className="efn-facts">
          <li data-testid="freshness-stored">
            Stored results: commit <code>{shortSha(snapshotSha)}</code>, saved{" "}
            {date}
          </li>
          <li data-testid="freshness-live">
            Live version: commit{" "}
            <code>{servingSha ? shortSha(servingSha) : "unknown"}</code>
          </li>
        </ul>
        <p className="efn-note">
          {checksUrl ? (
            <a
              href={checksUrl}
              target="_blank"
              rel="noreferrer"
              data-testid="freshness-live-checks"
            >
              See the live commit&apos;s own CI checks on GitHub
            </a>
          ) : (
            <a href={`${REPO}/actions`} target="_blank" rel="noreferrer">
              See revision-bound CI runs on GitHub
            </a>
          )}
        </p>
      </div>
    </div>
  );
}

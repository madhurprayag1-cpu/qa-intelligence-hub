import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { expectScopedViewStyles, readSource } from "../test/styleHygiene";
import { EvidenceFreshnessNotice } from "./EvidenceFreshnessNotice";

const NOW = Date.parse("2027-01-02T12:00:00Z");
const SNAP = "a".repeat(40);
const LIVE = "1aae796745ea44dae65c008f9836614b863ab41d";
const REPO = "https://github.com/madhurprayag1-cpu/qa-intelligence-hub";

function show(
  freshness: Parameters<typeof EvidenceFreshnessNotice>[0]["freshness"],
) {
  return render(<EvidenceFreshnessNotice freshness={freshness} now={NOW} />);
}

describe("EvidenceFreshnessNotice", () => {
  it("shows nothing when the results are from the live revision", () => {
    const { container } = show({
      status: "CURRENT_REVISION",
      snapshot_commit_sha: LIVE,
      serving_commit_sha: LIVE,
    });
    expect(container).toBeEmptyDOMElement();
  });

  it("says the results are for the live version when CI saved them for that exact commit", () => {
    show({
      status: "CURRENT_REVISION",
      source: "published_for_revision",
      snapshot_commit_sha: LIVE,
      serving_commit_sha: LIVE,
    });
    const note = screen.getByTestId("evidence-freshness-match");
    expect(note).toHaveTextContent("These results are for the live version");
    expect(note).toHaveTextContent("1aae796");
    expect(screen.queryByTestId("evidence-freshness-warning")).toBeNull();
  });

  it("never claims a match when the published source does not carry the live commit", () => {
    const { container } = show({
      status: "CURRENT_REVISION",
      source: "published_for_revision",
      snapshot_commit_sha: SNAP,
      serving_commit_sha: LIVE,
    });
    expect(container).toBeEmptyDOMElement();
  });

  it("treats the API's RECENT_REVISION status like a calm earlier-commit note", () => {
    show({
      status: "RECENT_REVISION",
      snapshot_commit_sha: SNAP,
      serving_commit_sha: LIVE,
      snapshot_timestamp: "2027-01-02T06:00:00Z",
    });
    expect(screen.getByTestId("evidence-freshness-warning")).toHaveAttribute("data-tone", "info");
  });

  it("is calm for recent results from a different commit (never called the one before), and still says they are not the live results", () => {
    show({
      status: "HISTORICAL_REVISION",
      snapshot_commit_sha: SNAP,
      serving_commit_sha: LIVE,
      snapshot_timestamp: "2027-01-02T06:00:00Z",
    });
    const box = screen.getByTestId("evidence-freshness-warning");
    expect(box).toHaveAttribute("data-tone", "info");
    expect(box).toHaveTextContent("different version than the live one");
    expect(box).toHaveTextContent("not the live version's own results");
    expect(box).not.toHaveTextContent(/just before|preceding|previous build/i);
    expect(screen.getByTestId("freshness-stored")).toHaveTextContent(
      "commit aaaaaaa, saved 2 Jan 2027",
    );
    expect(screen.getByTestId("freshness-live")).toHaveTextContent(
      "commit 1aae796",
    );
  });

  it("links to the live commit's own CI checks, built from the serving SHA", () => {
    show({
      status: "HISTORICAL_REVISION",
      snapshot_commit_sha: SNAP,
      serving_commit_sha: LIVE,
      snapshot_timestamp: "2027-01-02T06:00:00Z",
    });
    expect(screen.getByTestId("freshness-live-checks")).toHaveAttribute(
      "href",
      `${REPO}/commit/${LIVE}/checks`,
    );
  });

  it("warns strongly when the stored results are more than 7 days old", () => {
    show({
      status: "HISTORICAL_REVISION",
      snapshot_commit_sha: SNAP,
      serving_commit_sha: LIVE,
      snapshot_timestamp: "2026-12-20T07:54:21Z",
    });
    const box = screen.getByTestId("evidence-freshness-warning");
    expect(box).toHaveAttribute("data-tone", "warning");
    expect(box).toHaveTextContent("old and are from an earlier version");
    expect(box).toHaveTextContent("13 days ago");
  });

  it("warns strongly just beyond 7 days, and stays calm at exactly 7 days", () => {
    const base = { status: "HISTORICAL_REVISION", snapshot_commit_sha: SNAP, serving_commit_sha: LIVE };
    const { unmount } = show({ ...base, snapshot_timestamp: "2026-12-26T11:00:00Z" });
    expect(screen.getByTestId("evidence-freshness-warning")).toHaveAttribute("data-tone", "warning");
    expect(screen.getByTestId("evidence-freshness-warning")).toHaveTextContent("7 days ago");
    unmount();
    show({ ...base, snapshot_timestamp: "2026-12-26T12:00:00Z" });
    expect(screen.getByTestId("evidence-freshness-warning")).toHaveAttribute("data-tone", "info");
  });

  it("warns strongly, with no checks link, when the live revision is unknown", () => {
    show({
      status: "UNKNOWN",
      snapshot_commit_sha: SNAP,
      serving_commit_sha: null,
      snapshot_timestamp: "2027-01-02T06:00:00Z",
    });
    const box = screen.getByTestId("evidence-freshness-warning");
    expect(box).toHaveAttribute("data-tone", "warning");
    expect(box).toHaveTextContent(
      "Not known if these results are from the version that is live",
    );
    expect(screen.getByTestId("freshness-live")).toHaveTextContent("unknown");
    expect(
      screen.queryByTestId("freshness-live-checks"),
    ).not.toBeInTheDocument();
  });

  it("warns strongly when the stored results record no commit, and never builds a link from a bad SHA", () => {
    show({
      status: "UNKNOWN",
      snapshot_commit_sha: null,
      serving_commit_sha: "../evil",
      snapshot_timestamp: null,
    });
    expect(screen.getByTestId("evidence-freshness-warning")).toHaveAttribute(
      "data-tone",
      "warning",
    );
    expect(
      screen.queryByTestId("freshness-live-checks"),
    ).not.toBeInTheDocument();
    expect(screen.getByRole("link")).toHaveAttribute("href", `${REPO}/actions`);
  });

  it("keeps its styles in EvidenceFreshnessNotice.css, scoped to the notice", () => {
    expectScopedViewStyles({
      source: readSource(import.meta.url, "./EvidenceFreshnessNotice.tsx"),
      css: readSource(import.meta.url, "./EvidenceFreshnessNotice.css"),
      rootClass: "efn-notice",
      prefix: "efn",
    });
  });
});

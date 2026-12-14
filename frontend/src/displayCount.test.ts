import { describe, expect, it } from "vitest";
import { displayCount } from "./displayCount";

describe("displayCount", () => {
  it("shows the number the API returned, including zero", () => {
    expect(displayCount(492, "ok")).toBe("492");
    expect(displayCount(0, "ok")).toBe("0");
  });

  it("shows an ellipsis while the request is in flight", () => {
    expect(displayCount(undefined, "loading")).toBe("\u2026");
  });

  it("says unavailable when the request failed or the field is missing", () => {
    expect(displayCount(undefined, "error")).toBe("unavailable");
    expect(displayCount(null, "error")).toBe("unavailable");
    expect(displayCount(undefined, "ok")).toBe("unavailable");
    expect(displayCount(Number.NaN, "ok")).toBe("unavailable");
  });
});

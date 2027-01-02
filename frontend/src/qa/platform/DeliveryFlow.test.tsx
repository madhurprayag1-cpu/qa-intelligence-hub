import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { request } from "../../api";
import { expectScopedViewStyles, readSource } from "../../test/styleHygiene";
import { DeliveryFlow } from "./DeliveryFlow";
import { FLOW_STEPS, WALKTHROUGH_SHA } from "./deliveryFlowSteps";

vi.mock("../../api", () => ({ request: vi.fn() }));

const REPO = "https://github.com/madhurprayag1-cpu/qa-intelligence-hub";

beforeEach(() => {
  vi.resetAllMocks();
});

describe("DeliveryFlow", () => {
  it("walks requirement 426 with the real, checked links", () => {
    vi.mocked(request).mockResolvedValue({ revision: WALKTHROUGH_SHA });
    render(<DeliveryFlow />);
    const hrefs = FLOW_STEPS.flatMap((step) => step.links.map((link) => link.href));
    expect(hrefs).toEqual([
      `${REPO}/issues/426`,
      `${REPO}/actions/runs/53297196321`,
      `${REPO}/pull/431`,
      `${REPO}/commit/${WALKTHROUGH_SHA}`,
      `${REPO}/actions/runs/53326560432`,
      `${REPO}/actions/runs/53324931120`,
    ]);
    expect(screen.getAllByRole("link").filter((a) => hrefs.includes(a.getAttribute("href") ?? ""))).toHaveLength(6);
    expect(screen.getByTestId("flow-step-release")).toHaveTextContent("Attempt 1 stopped");
    expect(screen.getByTestId("flow-step-release")).toHaveTextContent("attempt 2 passed");
  });

  it("is honest that an AI agent wrote the change and that some steps were started by hand", () => {
    vi.mocked(request).mockResolvedValue({ revision: WALKTHROUGH_SHA });
    render(<DeliveryFlow />);
    const note = screen.getByTestId("delivery-flow-honesty");
    expect(note).toHaveTextContent("AI agent wrote this change");
    expect(note).toHaveTextContent("started several steps by hand");
    expect(note).toHaveTextContent("not switched on yet");
    expect(screen.getByTestId("flow-step-change")).toHaveTextContent("Started by hand");
  });

  it("shows the live revision and links to its own CI checks", async () => {
    const later = "c".repeat(40);
    vi.mocked(request).mockResolvedValue({ revision: later });
    render(<DeliveryFlow />);
    expect(await screen.findByText(/a later release than the one walked through/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "CI checks of the live commit" })).toHaveAttribute(
      "href",
      `${REPO}/commit/${later}/checks`,
    );
  });

  it("says the live version matches when it is the walkthrough commit", async () => {
    vi.mocked(request).mockResolvedValue({ revision: WALKTHROUGH_SHA });
    render(<DeliveryFlow />);
    expect(await screen.findByTestId("flow-live-revision")).toHaveTextContent("the commit from this walkthrough");
  });

  it("says so, and builds no link from it, when the live revision is unknown or invalid", async () => {
    vi.mocked(request).mockResolvedValue({ revision: "unknown" });
    render(<DeliveryFlow />);
    expect(await screen.findByText("The live version could not be read right now.")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "CI checks of the live commit" })).not.toBeInTheDocument();
  });

  it("handles a failed health request", async () => {
    vi.mocked(request).mockRejectedValue(new Error("down"));
    render(<DeliveryFlow />);
    expect(await screen.findByText("The live version could not be read right now.")).toBeInTheDocument();
  });

  it("keeps its styles in DeliveryFlow.css, scoped to the page", () => {
    expectScopedViewStyles({
      source: readSource(import.meta.url, "./DeliveryFlow.tsx"),
      css: readSource(import.meta.url, "./DeliveryFlow.css"),
      rootClass: "dfl-flow",
      prefix: "dfl",
    });
  });
});

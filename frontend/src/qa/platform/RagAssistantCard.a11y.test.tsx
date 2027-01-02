import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { RagAssistantCard } from "./RagAssistantCard";
import type { QaPlatformState } from "../useQaPlatform";

function cardState(ragLoading: boolean): QaPlatformState {
  return {
    aiInfo: null,
    handleRunRAG: vi.fn(),
    ragQueryText: "",
    setRagQueryText: vi.fn(),
    ragLoading,
    ragResult: null,
  } as unknown as QaPlatformState;
}

describe("RagAssistantCard accessibility", () => {
  it("names the question input", () => {
    render(<RagAssistantCard qa={cardState(false)} />);
    expect(screen.getByRole("textbox", { name: "Ask a policy question" })).toBeTruthy();
  });

  it("keeps an accessible name on the submit button while it shows a spinner", () => {
    render(<RagAssistantCard qa={cardState(true)} />);
    expect(screen.getByRole("button", { name: "Loading" })).toBeTruthy();
  });
});

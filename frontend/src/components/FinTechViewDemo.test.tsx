import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it } from "vitest";
import { clearDemo } from "../demo/demoStore";
import { jsonResponse, stubFetch } from "../test/fetchMock";
import { DemoWritesContext, ReadOnlyDemoContext } from "./ReadOnlyDemoContext";
import { FinTechView } from "./FinTechView";

beforeEach(() => clearDemo("fintech"));

it("on the public site a visitor opens two accounts and moves money with no save request sent", async () => {
  const fetchMock = stubFetch(() => jsonResponse({ detail: "no" }, 404));
  const user = userEvent.setup();
  render(
    <ReadOnlyDemoContext.Provider value>
      <DemoWritesContext.Provider value>
        <FinTechView />
      </DemoWritesContext.Provider>
    </ReadOnlyDemoContext.Provider>,
  );
  expect(await screen.findByTestId("domain-demo-note")).toHaveTextContent("Demo mode");
  expect(screen.queryByTestId("fintech-accounts-hidden")).not.toBeInTheDocument();

  const open = screen.getByTestId("submit-new-account-btn");
  await waitFor(() => expect(open).toBeEnabled());
  await user.click(open);
  await waitFor(() => expect(screen.getByText(/created with initial balance/)).toBeInTheDocument());
  await user.click(open);
  await waitFor(() => expect(screen.getByTestId("select-transfer-dest").querySelectorAll("option")).toHaveLength(2));

  const transfer = screen.getByTestId("submit-transfer-btn");
  await waitFor(() => expect(transfer).toBeEnabled());
  await user.click(transfer);
  expect(await screen.findByText(/SETTLED: \$250\.00 transferred/)).toBeInTheDocument();

  const writes = fetchMock.mock.calls.filter(([, init]) => init?.method && init.method !== "GET");
  expect(writes).toEqual([]);
  expect(screen.getByTestId("select-transfer-defect")).toBeDisabled();
  expect(screen.getByTestId("submit-swift-btn")).toBeDisabled();
});

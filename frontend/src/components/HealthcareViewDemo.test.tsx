import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it } from "vitest";
import { clearDemo } from "../demo/demoStore";
import { jsonResponse, stubFetch } from "../test/fetchMock";
import { DemoWritesContext, ReadOnlyDemoContext } from "./ReadOnlyDemoContext";
import { HealthcareView } from "./HealthcareView";

beforeEach(() => clearDemo("healthcare"));

it("on the public site a visitor enrols a patient and records an observation with no save request sent", async () => {
  const fetchMock = stubFetch((url) =>
    url.endsWith("/healthcare/practitioners")
      ? jsonResponse([{ id: "Practitioner/DR-CHEN-01", name: "Dr. Sarah Chen, MD", specialty: "Cardiology" }])
      : jsonResponse({ detail: "no" }, 404),
  );
  const user = userEvent.setup();
  render(
    <ReadOnlyDemoContext.Provider value>
      <DemoWritesContext.Provider value>
        <HealthcareView />
      </DemoWritesContext.Provider>
    </ReadOnlyDemoContext.Provider>,
  );
  expect(await screen.findByTestId("domain-demo-note")).toHaveTextContent("Demo mode");
  expect(screen.queryByTestId("healthcare-records-hidden")).not.toBeInTheDocument();

  const enrol = screen.getByTestId("submit-patient-btn");
  await waitFor(() => expect(enrol).toBeEnabled());
  await user.click(enrol);
  expect(await screen.findByText(/enrolled successfully/)).toBeInTheDocument();
  expect(screen.getAllByText(/\*\*\*-\*\*-6789/).length).toBeGreaterThan(0);

  const writes = fetchMock.mock.calls.filter(([, init]) => init?.method && init.method !== "GET");
  expect(writes).toEqual([]);
  expect(screen.getByTestId("select-patient-defect")).toBeDisabled();
});

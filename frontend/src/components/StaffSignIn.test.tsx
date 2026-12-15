import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
import { PUBLIC_DEMO_BLOCKED_DETAIL, logout } from "../api";
import { QaPlatformView } from "../qa/QaPlatformView";
import { useQaPlatform } from "../qa/useQaPlatform";
import { at } from "../test/at";
import { jsonResponse, requestHeader, requestJsonBody, requestUrl, stubFetch } from "../test/fetchMock";

const PASSENGER_TOKEN = "passenger-token";
const QA_TOKEN = "qa-engineer-token";
const QA_USER = { id: 201, email: "qa@qahub.io", name: "Bob QE", role: "qa_engineer" };
const FORBIDDEN = { detail: "Forbidden: Insufficient privileges. Required one of: ['qa_engineer'], your role: 'passenger'" };
const GATE_RESULT = {
  run_id: "GATE-1",
  policy_name: "PRODUCTION_STRICT",
  status: "PASSED",
  passed: true,
  pass_rate: 100,
  violations: [],
  metrics: {},
  timestamp: "2026-12-15T10:00:00Z",
};

function QaHarness() {
  const qa = useQaPlatform();
  return <QaPlatformView qa={qa} aiProviderStatus={null} />;
}

/** Backend stand-in: the passenger token gets 403 on the staff route, the QA engineer token 200. */
function stubBackend(gateRefusal: { status: number; body: unknown } = { status: 403, body: FORBIDDEN }) {
  return stubFetch((url, init) => {
    if (url.endsWith("/auth/login")) return jsonResponse({ access_token: QA_TOKEN, token_type: "bearer", user: QA_USER });
    if (url.endsWith("/quality-gate/evaluate")) {
      return requestHeader(init, "Authorization") === `Bearer ${QA_TOKEN}`
        ? jsonResponse(GATE_RESULT)
        : jsonResponse(gateRefusal.body, gateRefusal.status);
    }
    if (url.includes("/quality-gate/runs")) return jsonResponse([]);
    return jsonResponse({}, 404);
  });
}

function gateCalls(fetchMock: ReturnType<typeof stubBackend>) {
  return fetchMock.mock.calls.filter(([url]) => requestUrl(url).endsWith("/quality-gate/evaluate"));
}

beforeEach(() => {
  logout();
  window.localStorage.setItem("qa_auth_token", PASSENGER_TOKEN);
});

describe("QA platform staff actions (P1-6)", () => {
  it("shows the QA engineer sign-in on 403, signs in and re-runs the quality gate", async () => {
    const fetchMock = stubBackend();
    render(<QaHarness />);

    fireEvent.click(screen.getByTestId("qa-subtab-gate"));
    fireEvent.click(await screen.findByTestId("evaluate-gate-btn"));

    const prompt = await screen.findByTestId("qa-staff-signin");
    expect(screen.getByTestId("qa-staff-signin-message")).toHaveTextContent("QA staff action");
    expect(screen.getByTestId("qa-staff-signin-message")).toHaveTextContent("403");
    expect(prompt).toHaveAttribute("role", "alert");
    // A refused staff call is not shown as a generic error, and no password is pre-filled.
    expect(screen.queryByTestId("error-banner")).not.toBeInTheDocument();
    expect(screen.getByTestId("qa-staff-signin-email")).toHaveValue("qa@qahub.io");
    expect(screen.getByTestId("qa-staff-signin-password")).toHaveValue("");
    expect(gateCalls(fetchMock)).toHaveLength(1);

    fireEvent.change(screen.getByTestId("qa-staff-signin-password"), { target: { value: "typed-by-user" } });
    fireEvent.click(screen.getByTestId("qa-staff-signin-submit"));

    expect(await screen.findByTestId("gate-evaluation-result")).toBeInTheDocument();
    expect(screen.queryByTestId("qa-staff-signin")).not.toBeInTheDocument();

    const login = fetchMock.mock.calls.find(([url]) => requestUrl(url).endsWith("/auth/login"));
    expect(requestJsonBody(login?.[1])).toEqual({ email: "qa@qahub.io", password: "typed-by-user" });
    const calls = gateCalls(fetchMock);
    expect(calls).toHaveLength(2);
    expect(requestHeader(at(calls, 0)[1], "Authorization")).toBe(`Bearer ${PASSENGER_TOKEN}`);
    expect(requestHeader(at(calls, 1)[1], "Authorization")).toBe(`Bearer ${QA_TOKEN}`);
    expect(window.localStorage.getItem("qa_auth_token")).toBe(QA_TOKEN);
  });

  it("keeps the prompt open with the login error when sign-in fails", async () => {
    const fetchMock = stubFetch((url) => {
      if (url.endsWith("/auth/login")) return jsonResponse({ detail: "Invalid email or password" }, 401);
      if (url.endsWith("/quality-gate/evaluate")) return jsonResponse(FORBIDDEN, 403);
      return jsonResponse([]);
    });
    render(<QaHarness />);

    fireEvent.click(screen.getByTestId("qa-subtab-gate"));
    fireEvent.click(await screen.findByTestId("evaluate-gate-btn"));
    await screen.findByTestId("qa-staff-signin");

    fireEvent.change(screen.getByTestId("qa-staff-signin-password"), { target: { value: "wrong" } });
    fireEvent.click(screen.getByTestId("qa-staff-signin-submit"));

    expect(await screen.findByTestId("qa-staff-signin-error")).toHaveTextContent("Invalid email or password");
    expect(screen.getByTestId("qa-staff-signin")).toBeInTheDocument();
    expect(gateCalls(fetchMock)).toHaveLength(1);
  });

  it("cancel closes the prompt without retrying", async () => {
    const fetchMock = stubBackend();
    render(<QaHarness />);

    fireEvent.click(screen.getByTestId("qa-subtab-gate"));
    fireEvent.click(await screen.findByTestId("evaluate-gate-btn"));
    fireEvent.click(await screen.findByTestId("qa-staff-signin-cancel"));

    await waitFor(() => expect(screen.queryByTestId("qa-staff-signin")).not.toBeInTheDocument());
    expect(gateCalls(fetchMock)).toHaveLength(1);
  });

  it("the read-only public demo block is not a sign-in prompt", async () => {
    stubBackend({ status: 403, body: { detail: PUBLIC_DEMO_BLOCKED_DETAIL } });
    render(<QaHarness />);

    fireEvent.click(screen.getByTestId("qa-subtab-gate"));
    fireEvent.click(await screen.findByTestId("evaluate-gate-btn"));

    expect(await screen.findByTestId("readonly-demo-notice")).toBeInTheDocument();
    expect(screen.queryByTestId("qa-staff-signin")).not.toBeInTheDocument();
  });
});

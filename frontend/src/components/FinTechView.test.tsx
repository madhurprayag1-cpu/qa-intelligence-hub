import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { jsonResponse, requestUrl, stubFetch } from "../test/fetchMock";
import { FinTechView } from "./FinTechView";

// Acquiring a demo session is not a domain write, so it is not counted.
function writeCalls(fetchMock: ReturnType<typeof stubFetch>) {
  return fetchMock.mock.calls.filter(
    ([url, init]) => init?.method && init.method !== "GET" && !requestUrl(url).endsWith("/auth/demo-session"),
  );
}

const SESSION = { access_token: "demo-token", user: { id: 1, email: "demo@example.org", name: "Demo", role: "tester" } };

function account(id: string, currency: string, balance: number) {
  return {
    account_id: id,
    account_holder: `Holder ${id}`,
    email: "api@example.org",
    iban: "DE00000000000000000001",
    bic_swift: "DEUTDEFFXXX",
    currency,
    balance,
    account_type: "CHECKING",
    kyc_tier: "TIER_1_BASIC",
    is_active: true,
  };
}

describe("FinTechView accounts overview", () => {
  it("shows an error state, not invented accounts, when accounts fail to load", async () => {
    const fetchMock = stubFetch(() => jsonResponse({ detail: "boom" }, 500));

    render(<FinTechView />);

    expect(await screen.findByTestId("accounts-unavailable")).toHaveTextContent("Accounts unavailable");
    expect(screen.queryByTestId("account-card-ACC-FT-001")).not.toBeInTheDocument();
    expect(screen.queryByTestId("account-card-ACC-FT-002")).not.toBeInTheDocument();
    expect(screen.queryByTestId("accounts-empty")).not.toBeInTheDocument();
    // Loading the page must not create accounts behind the user's back.
    expect(writeCalls(fetchMock)).toHaveLength(0);
  });

  it("shows an empty state when the API returns no accounts", async () => {
    const fetchMock = stubFetch((url) => (url.endsWith("/auth/demo-session") ? jsonResponse(SESSION) : jsonResponse([])));

    render(<FinTechView />);

    expect(await screen.findByTestId("accounts-empty")).toHaveTextContent("No accounts yet");
    expect(screen.queryByTestId("accounts-unavailable")).not.toBeInTheDocument();
    expect(screen.queryByTestId("account-card-ACC-FT-001")).not.toBeInTheDocument();
    expect(writeCalls(fetchMock)).toHaveLength(0);
  });

  it("lists the accounts the API returns", async () => {
    stubFetch((url) =>
      url.endsWith("/fintech/accounts")
        ? jsonResponse([
            {
              account_id: "ACC-API-1",
              account_holder: "API Holder",
              email: "api@example.org",
              iban: "US00000000000000000001",
              bic_swift: "CHASUS33XXX",
              currency: "USD",
              balance: 42,
              account_type: "CHECKING",
              kyc_tier: "TIER_1_BASIC",
              is_active: true,
            },
          ])
        : jsonResponse([]),
    );

    render(<FinTechView />);

    expect(await screen.findByTestId("account-card-ACC-API-1")).toHaveTextContent("API Holder");
    expect(screen.queryByTestId("accounts-empty")).not.toBeInTheDocument();
  });

  it("selects an account card from the keyboard (Enter), not only by mouse", async () => {
    const fetchMock = stubFetch((url) =>
      url.endsWith("/fintech/accounts")
        ? jsonResponse([account("ACC-K-1", "USD", 10), account("ACC-K-2", "EUR", 20)])
        : jsonResponse([]),
    );

    render(<FinTechView />);

    const second = await screen.findByTestId("account-card-ACC-K-2");
    expect(second).toHaveAttribute("role", "button");
    expect(second).toHaveAttribute("tabIndex", "0");
    expect(second).toHaveAttribute("aria-pressed", "false");

    fireEvent.keyDown(second, { key: "Enter" });

    expect(second).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByTestId("account-card-ACC-K-1")).toHaveAttribute("aria-pressed", "false");
    await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => requestUrl(url).includes("ACC-K-2"))).toBe(true));
  });

  it("shows the API error with a retry button, and retry loads the accounts", async () => {
    window.localStorage.setItem("qa_auth_token", "valid-token");
    let accountCalls = 0;
    stubFetch((url) => {
      if (url.endsWith("/fintech/accounts")) {
        accountCalls += 1;
        return accountCalls === 1
          ? jsonResponse({ detail: "Ledger service unavailable" }, 503)
          : jsonResponse([account("ACC-RETRY-1", "USD", 10)]);
      }
      return jsonResponse([]);
    });

    render(<FinTechView />);

    expect(await screen.findByTestId("accounts-load-error")).toHaveTextContent("Ledger service unavailable");
    fireEvent.click(screen.getByTestId("accounts-load-error-retry"));

    expect(await screen.findByTestId("account-card-ACC-RETRY-1")).toBeInTheDocument();
    expect(screen.queryByTestId("accounts-unavailable")).not.toBeInTheDocument();
  });

  it("formats each balance in the account's own currency, not always with a dollar sign", async () => {
    window.localStorage.setItem("qa_auth_token", "valid-token");
    stubFetch((url) =>
      url.endsWith("/fintech/accounts")
        ? jsonResponse([account("ACC-EUR", "EUR", 1000), account("ACC-USD", "USD", 2500.5)])
        : jsonResponse([]),
    );

    render(<FinTechView />);

    const eurCard = await screen.findByTestId("account-card-ACC-EUR");
    const eurBalance = eurCard.querySelector('[data-testid="account-balance"]');
    expect(eurBalance).toHaveTextContent("€");
    expect(eurBalance).not.toHaveTextContent("$");
    const usdBalance = screen.getByTestId("account-card-ACC-USD").querySelector('[data-testid="account-balance"]');
    expect(usdBalance).toHaveTextContent("$2,500.50");
  });
});

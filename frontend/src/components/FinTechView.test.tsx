import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { at } from "../test/at";
import { jsonResponse, requestHeader, requestJsonBody, requestUrl, stubFetch } from "../test/fetchMock";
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

  it("keeps the chosen account and transfer route when the accounts load again after a failure", async () => {
    let accountsUp = true;
    const fetchMock = stubFetch((url) => {
      if (!url.endsWith("/fintech/accounts")) return jsonResponse([]);
      return accountsUp
        ? jsonResponse([account("ACC-1", "USD", 10), account("ACC-2", "USD", 20), account("ACC-3", "USD", 30)])
        : jsonResponse({ detail: "Ledger service unavailable" }, 503);
    });

    render(<FinTechView />);
    fireEvent.click(await screen.findByTestId("account-card-ACC-3"));
    fireEvent.change(screen.getByTestId("select-transfer-source"), { target: { value: "ACC-2" } });
    fireEvent.change(screen.getByTestId("select-transfer-dest"), { target: { value: "ACC-3" } });

    accountsUp = false;
    fireEvent.click(screen.getByTestId("fintech-refresh-btn"));
    await screen.findByTestId("accounts-load-error");
    accountsUp = true;
    fireEvent.click(screen.getByTestId("accounts-load-error-retry"));

    expect(await screen.findByTestId("account-card-ACC-3")).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByTestId("select-transfer-source")).toHaveValue("ACC-2");
    expect(screen.getByTestId("select-transfer-dest")).toHaveValue("ACC-3");
    await waitFor(() => {
      const statements = fetchMock.mock.calls.map(([url]) => requestUrl(url)).filter((url) => url.includes("ACC-"));
      expect(statements.at(-1)).toContain("ACC-3");
    });
  });

  it("does not undo an account choice made while the accounts are refreshing", async () => {
    let calls = 0;
    let answer: (response: Response) => void = () => {};
    const accounts = [account("ACC-1", "USD", 10), account("ACC-2", "USD", 20)];
    stubFetch((url) => {
      if (!url.endsWith("/fintech/accounts")) return jsonResponse([]);
      calls += 1;
      if (calls === 1) return jsonResponse(accounts);
      return new Promise<Response>((resolve) => {
        answer = resolve;
      });
    });

    render(<FinTechView />);
    await screen.findByTestId("account-card-ACC-2");
    fireEvent.click(screen.getByTestId("fintech-refresh-btn"));
    await waitFor(() => expect(calls).toBe(2));
    fireEvent.click(screen.getByTestId("account-card-ACC-2"));
    answer(jsonResponse([account("ACC-1", "USD", 11), account("ACC-2", "USD", 22)]));

    await waitFor(() => expect(screen.getByTestId("account-card-ACC-2")).toHaveTextContent("22"));
    expect(screen.getByTestId("account-card-ACC-2")).toHaveAttribute("aria-pressed", "true");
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

describe("FinTechView answers that arrive out of order", () => {
  type Held = { url: string; answer: (body: unknown, status?: number) => Promise<void> };

  /** Loads three accounts, then holds every later request until the test answers it. */
  async function openWithHeldRequests() {
    const held: Held[] = [];
    let hold = false;
    const accounts = [account("ACC-1", "USD", 10), account("ACC-2", "USD", 20), account("ACC-3", "USD", 30)];
    stubFetch((url) => {
      if (url.endsWith("/auth/demo-session")) return jsonResponse(SESSION);
      if (!hold) return url.endsWith("/fintech/accounts") ? jsonResponse(accounts) : jsonResponse([]);
      return new Promise<Response>((resolve) => {
        held.push({
          url,
          answer: (body, status) =>
            act(async () => {
              resolve(jsonResponse(body, status));
              await new Promise((done) => setTimeout(done, 0));
            }),
        });
      });
    });
    render(<FinTechView />);
    await screen.findByText("No transaction records found for this account.");
    hold = true;
    /** Waits for the nth held request whose URL contains the text. */
    const request = (part: string, nth = 0) =>
      waitFor(() => at(held.filter(({ url }) => url.includes(part)), nth));
    return { accounts, request };
  }

  const statement = (accId: string, id: string) => ({
    transaction_id: id,
    source_account_id: accId,
    destination_account_id: "ACC-X",
    amount: 5,
    currency: "USD",
    status: "SETTLED",
  });

  it.each([
    ["the refresh answers last", false],
    ["the refresh answers first", true],
  ])("an account opened during a refresh ends the loading state and is kept: %s", async (_name, refreshFirst) => {
    const { accounts, request } = await openWithHeldRequests();
    const opened = account("ACC-9", "USD", 90);

    fireEvent.click(screen.getByTestId("fintech-refresh-btn"));
    const refresh = await request("/fintech/accounts");
    fireEvent.click(screen.getByTestId("submit-new-account-btn"));
    await (await request("/fintech/accounts", 1)).answer(opened, 201);
    const newer = await request("/fintech/accounts", 2);
    if (refreshFirst) await refresh.answer(accounts);
    await newer.answer([...accounts, opened]);
    if (!refreshFirst) await refresh.answer(accounts);
    await (await request("ACC-9", 1)).answer([statement("ACC-9", "TX-NEW")]);

    expect(screen.queryByTestId("accounts-loading")).not.toBeInTheDocument();
    expect(screen.getByTestId("account-card-ACC-9")).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByTestId("transactions-table")).toHaveTextContent("TX-NEW");
  });

  it("an account opened during a Retry clears the old load error", async () => {
    const { accounts, request } = await openWithHeldRequests();
    const opened = account("ACC-9", "USD", 90);
    fireEvent.click(screen.getByTestId("fintech-refresh-btn"));
    await (await request("/fintech/accounts")).answer({ detail: "Ledger service unavailable" }, 503);

    fireEvent.click(screen.getByTestId("accounts-load-error-retry"));
    await request("/fintech/accounts", 1);
    fireEvent.click(screen.getByTestId("submit-new-account-btn"));
    await (await request("/fintech/accounts", 2)).answer(opened, 201);
    await (await request("/fintech/accounts", 3)).answer([...accounts, opened]);

    expect(screen.queryByTestId("accounts-loading")).not.toBeInTheDocument();
    expect(screen.queryByTestId("accounts-load-error")).not.toBeInTheDocument();
  });

  it("ends the loading state when the list after opening an account fails", async () => {
    const { request } = await openWithHeldRequests();
    fireEvent.click(screen.getByTestId("fintech-refresh-btn"));
    await request("/fintech/accounts");
    fireEvent.click(screen.getByTestId("submit-new-account-btn"));
    await (await request("/fintech/accounts", 1)).answer(account("ACC-9", "USD", 90), 201);
    await (await request("/fintech/accounts", 2)).answer({ detail: "Ledger service unavailable" }, 503);

    expect(screen.queryByTestId("accounts-loading")).not.toBeInTheDocument();
    expect(screen.getByTestId("accounts-load-error")).toHaveTextContent("Ledger service unavailable");
    expect(screen.getByTestId("account-card-ACC-9")).toBeInTheDocument();
  });

  it.each([
    ["the accounts load again", 200],
    ["the accounts fail to load again", 503],
  ])("shows the statement of the account picked during a transfer when %s", async (_name, status) => {
    const { accounts, request } = await openWithHeldRequests();

    fireEvent.click(screen.getByTestId("submit-transfer-btn"));
    const transfer = await request("/fintech/transfers");
    fireEvent.click(screen.getByTestId("account-card-ACC-3"));
    await (await request("ACC-3")).answer([statement("ACC-3", "TX-BEFORE")]);
    await transfer.answer({
      transaction_id: "TX-1",
      currency: "USD",
      status: "SETTLED",
      amount: "250",
      source_account_id: "ACC-1",
      destination_account_id: "ACC-2",
    });
    const list = await request("/fintech/accounts", 0);
    await list.answer(status === 200 ? accounts : { detail: "Ledger service unavailable" }, status);
    await (await request("ACC-3", 1)).answer([statement("ACC-3", "TX-AFTER")]);
    if (status === 200) await (await request("ACC-3", 2)).answer([statement("ACC-3", "TX-AFTER")]);

    await waitFor(() => expect(screen.getByTestId("transactions-table")).toHaveTextContent("TX-AFTER"));
    expect(screen.getByText(/Statement History for/)).toHaveTextContent("ACC-3");
  });
});

describe("FinTechView SWIFT transfer (staff only, P1-6)", () => {
  const QA_TOKEN = "qa-engineer-token";
  const FORBIDDEN = { detail: "Forbidden: Insufficient privileges. Required one of: ['qa_engineer'], your role: 'passenger'" };

  it("asks the passenger session to sign in as a QA engineer on 403, then submits the transfer", async () => {
    window.localStorage.setItem("qa_auth_token", "passenger-token");
    const fetchMock = stubFetch((url, init) => {
      if (url.endsWith("/auth/login")) {
        return jsonResponse({
          access_token: QA_TOKEN,
          token_type: "bearer",
          user: { id: 201, email: "qa@qahub.io", name: "Bob QE", role: "qa_engineer" },
        });
      }
      if (url.endsWith("/fintech/transfers/swift")) {
        return requestHeader(init, "Authorization") === `Bearer ${QA_TOKEN}`
          ? jsonResponse({ status: "ACCEPTED_SETTLEMENT_IN_PROCESS", iso_standard: "pain.001.001.09", instruction_id: "INST-1" }, 201)
          : jsonResponse(FORBIDDEN, 403);
      }
      return jsonResponse([]);
    });

    render(<FinTechView />);
    fireEvent.click(await screen.findByTestId("submit-swift-btn"));

    expect(await screen.findByTestId("fintech-staff-signin")).toHaveAttribute("role", "alert");
    expect(screen.getByTestId("fintech-staff-signin-message")).toHaveTextContent("SWIFT transfer");
    expect(screen.queryByTestId("fintech-error-banner")).not.toBeInTheDocument();
    expect(screen.queryByTestId("swift-result-box")).not.toBeInTheDocument();

    fireEvent.change(screen.getByTestId("fintech-staff-signin-password"), { target: { value: "typed-by-user" } });
    fireEvent.click(screen.getByTestId("fintech-staff-signin-submit"));

    expect(await screen.findByTestId("swift-status")).toHaveTextContent("ACCEPTED_SETTLEMENT_IN_PROCESS");
    // Nothing goes to a real payment network, and the message must say so.
    expect(screen.getByTestId("fintech-success-banner")).toHaveTextContent(/^\W*Simulated SWIFT message processed: /);
    expect(screen.queryByTestId("fintech-staff-signin")).not.toBeInTheDocument();
    const swiftCalls = fetchMock.mock.calls.filter(([url]) => requestUrl(url).endsWith("/fintech/transfers/swift"));
    expect(swiftCalls).toHaveLength(2);
    expect(requestHeader(at(swiftCalls, 1)[1], "Authorization")).toBe(`Bearer ${QA_TOKEN}`);
    // pain.001 needs each party's name and agent BIC; without them the backend answers 422.
    const body = requestJsonBody(at(swiftCalls, 1)[1]) as Record<string, unknown>;
    for (const field of ["debtor_name", "debtor_agent_bic", "creditor_name", "creditor_agent_bic"]) {
      expect(typeof body[field] === "string" && body[field] !== "", field).toBe(true);
    }
    expect(body.instructed_currency).toBe("USD");
  });
});

describe("FinTechView defect hooks", () => {
  // Each form offers only the defects its route really fires (backend
  // routers/fintech.py resolve_defect: one registry defect per header).
  const optionValues = (testId: string) =>
    Array.from(screen.getByTestId<HTMLSelectElement>(testId).options).map((option) => option.value);

  it("offers each form only the defects that fire on its route", async () => {
    stubFetch((url) => (url.endsWith("/auth/demo-session") ? jsonResponse(SESSION) : jsonResponse([])));

    render(<FinTechView />);
    await screen.findByTestId("accounts-empty");

    expect(optionValues("select-transfer-defect")).toEqual([
      "",
      "DEF-FT-001",
      "DOUBLE_DEBIT_RACE",
      "DEF-FT-003",
      "KYC_TIER_LIMIT_BYPASS",
    ]);
    expect(optionValues("select-fraud-defect")).toEqual(["", "DEF-FT-004", "FRAUD_VELOCITY_BYPASS"]);
  });
});

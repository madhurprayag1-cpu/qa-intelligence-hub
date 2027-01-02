import React, { useEffect, useRef, useState } from "react";
import {
  evaluateFintechFraud,
  isAbortError,
  isStaffAuthError,
  staffSignInMessage,
  submitFintechSwiftTransfer,
  verifyFintechKYC,
} from "../api";
import type { ApiRequestBody } from "../apiContract";
import { DemoNote } from "../demo/DemoNote";
import { DEMO_FINTECH_API, REAL_FINTECH_API } from "../demo/fintechApi";
import { HEALTH_CHECK_FAILED, useDemoReads } from "../hooks/useDemoReads";
import { useLatestRequest } from "../hooks/useLatestRequest";
import { onActivationKey } from "../utils/keyboard";
import { formatMoney } from "../utils/money";
import { LoadError, LoadingSkeleton } from "./DataState";
import { ErrorBoundary } from "./ErrorBoundary";
import { FinTechStatementView } from "./FinTechStatementView";
import { DefectSwitchOffNote, HiddenInDemoNotice } from "./HiddenInDemo";
import { useDemoWrites, useReadOnlyDemo, writeActionProps } from "./ReadOnlyDemoContext";
import { StatusBanner } from "./SectionBanners";
import { StaffSignIn } from "./StaffSignIn";
import type {
  BankAccount,
  FraudEvaluationResponse,
  KYCVerificationResponse,
  LedgerTransaction,
  LedgerTransferReceipt,
} from "../types";

// Synthetic demo identifiers. Uses the Web Crypto API rather than Math.random so
// generated IDs are unpredictable (CodeQL js/insecure-randomness); first digit is 1-9.
function randomDigits(length: number): string {
  const bytes = new Uint8Array(length);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, (b, i) => (i === 0 ? 1 + (b % 9) : b % 10)).join("");
}

// Plain-language meanings for the banking jargon this view shows.
const FINTECH_GLOSSARY: ReadonlyArray<readonly [string, string]> = [
  ["KYC", "Know Your Customer: checking who a customer really is before they can use an account."],
  ["AML", "Anti-Money Laundering: screening that stops criminal money moving through the bank."],
  ["OFAC sanctions", "A US government list of people and companies that banks must not do business with."],
  ["Double-entry ledger", "Every transfer writes a debit on one account and an equal credit on another, so the books always balance."],
  ["SWIFT", "The network banks use to send payment messages to each other across borders."],
  ["ISO 20022 / pain.001", "A standard format for payment messages; pain.001 is the message a customer sends to start a credit transfer."],
  ["IBAN", "International Bank Account Number: the standard way to write a bank account number for cross-border payments."],
  ["2FA", "Two-factor authentication: a second check, such as a one-time code, before a risky payment goes through."],
];

// Synthetic parties of the demo pain.001 message; pain.001 requires each
// party's name and its bank's BIC next to the IBANs entered in the form.
type SwiftCurrency = NonNullable<ApiRequestBody<"/fintech/transfers/swift", "post">["instructed_currency"]>;
const SWIFT_DEBTOR = { name: "Alex Vance", bic: "CHASUS33XXX" } as const;
const SWIFT_CREDITOR = { name: "Northwind Trading Ltd", bic: "NWBKGB2LXXX" } as const;

function FinTechViewInner({ readOnlyDemo: readOnlyDemoProp }: { readOnlyDemo?: boolean } = {}) {
  // The app shell provides the read-only demo flag through ReadOnlyDemoContext;
  // an explicit prop still wins (tests, stories).
  const readOnlyDemoShell = useReadOnlyDemo(readOnlyDemoProp);
  // On the confirmed read-only public site the account journey runs as a browser-only demo.
  const demoWrites = useDemoWrites() && readOnlyDemoProp === undefined;
  const readOnlyDemo = readOnlyDemoShell && !demoWrites;
  const { demoReads, recheck } = useDemoReads(readOnlyDemo);
  const defectsOff = demoWrites || demoReads === "hidden";
  // Real API, or the tab-only demo copy of it.
  const api = demoWrites ? DEMO_FINTECH_API : REAL_FINTECH_API;
  // State: Accounts & Active Selection
  const [accounts, setAccounts] = useState<BankAccount[]>([]);
  const [accountsLoadError, setAccountsLoadError] = useState<string | null>(null);
  const [accountsLoaded, setAccountsLoaded] = useState(false);
  const [selectedAccountId, setSelectedAccountId] = useState<string>("");
  // Read when an accounts answer lands, so it sees a choice made while it was loading.
  const chosenAccountId = useRef("");
  // The transfer source now, read the same way.
  const transferSourceRef = useRef("");
  useEffect(() => {
    chosenAccountId.current = selectedAccountId;
  }, [selectedAccountId]);
  const [transactions, setTransactions] = useState<LedgerTransaction[]>([]);
  const [transactionsLoading, setTransactionsLoading] = useState(false);
  const [transactionsError, setTransactionsError] = useState<string | null>(null);
  const latestAccounts = useLatestRequest();
  const latestTransactions = useLatestRequest();

  // State: Account Creation
  const [newHolder, setNewHolder] = useState("Alex Vance");
  const [newEmail, setNewEmail] = useState("alex.vance@example.org");
  const [newCurrency, setNewCurrency] = useState("USD");
  const [newType, setNewType] = useState("CHECKING");
  const [newInitialBalance, setNewInitialBalance] = useState("5000");

  // State: KYC Onboarding
  const [kycCustomerId, setKycCustomerId] = useState("CUST-FT-101");
  const [kycFullName, setKycFullName] = useState("Alex Vance");
  const [kycIncome, setKycIncome] = useState("7500");
  const [kycDob, setKycDob] = useState("1988-11-20");
  const [kycDocNum, setKycDocNum] = useState("PASSPORT-US-998822");
  const [kycResult, setKycResult] = useState<KYCVerificationResponse | null>(null);

  // State: Fund Transfer
  const [transferSource, setTransferSource] = useState<string>("");
  const [transferDest, setTransferDest] = useState<string>("");
  useEffect(() => {
    transferSourceRef.current = transferSource;
  }, [transferSource]);
  const [transferAmount, setTransferAmount] = useState<string>("250.00");
  const [transferDefect, setTransferDefect] = useState<string>("");
  const [lastTransferResult, setLastTransferResult] = useState<LedgerTransferReceipt | null>(null);

  // State: SWIFT / ISO 20022
  const [swiftMsgId, setSwiftMsgId] = useState("MSG-2026-PAIN001-01");
  const [debtorIban, setDebtorIban] = useState("US89370400440532013000");
  const [creditorIban, setCreditorIban] = useState("GB29NWBK60161331926819");
  const [swiftAmount, setSwiftAmount] = useState("15000.00");
  const [swiftCurrency, setSwiftCurrency] = useState<SwiftCurrency>("USD");
  const [swiftResult, setSwiftResult] = useState<Record<string, unknown> | null>(null);
  // SWIFT is staff-only (roadmap P1-6): a 401/403 shows the QA engineer sign-in.
  const [swiftSignInPrompt, setSwiftSignInPrompt] = useState<string | null>(null);

  // State: Fraud Engine
  const [fraudAccountId, setFraudAccountId] = useState("ACC-FT-001");
  const [fraudAmount, setFraudAmount] = useState("12000.00");
  const [fraudVelocity, setFraudVelocity] = useState("5");
  const [fraudOrigin, setFraudOrigin] = useState("US");
  const [fraudDest, setFraudDest] = useState("NG");
  const [fraudDefect, setFraudDefect] = useState<string>("");
  const [fraudResult, setFraudResult] = useState<FraudEvaluationResponse | null>(null);

  // Status & Feedback
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);

  const loadTransactions = async (accId: string) => {
    setTransactionsLoading(true);
    setTransactionsError(null);
    try {
      const txns = await latestTransactions((signal) => api.fetchFintechTransactions(accId, { signal }));
      setTransactions(txns);
      setTransactionsLoading(false);
    } catch (err: unknown) {
      // A newer selection superseded this request; its own result will land.
      if (isAbortError(err)) return;
      setTransactions([]);
      setTransactionsError(err instanceof Error ? err.message : "Failed to fetch account transactions");
      setTransactionsLoading(false);
    }
  };

  const selectAccount = (accId: string) => {
    setSelectedAccountId(accId);
    void loadTransactions(accId);
  };

  // Every accounts answer goes through here, so whichever load is the newest ends the loading state.
  const showAccounts = async (accs: BankAccount[]) => {
    setAccountsLoadError(null);
    setAccountsLoaded(true);
    setAccounts(accs);
    const [firstAccount, secondAccount] = accs;
    if (firstAccount) {
      // A reload keeps the chosen account and transfer route while the list still has them.
      const listed = (accId: string) => accs.some((acc) => acc.account_id === accId);
      const first = firstAccount.account_id;
      const selected = listed(chosenAccountId.current) ? chosenAccountId.current : first;
      setSelectedAccountId(selected);
      const source = listed(transferSourceRef.current) ? transferSourceRef.current : first;
      setTransferSource(source);
      // The destination is never the source: the first other account, unless a still-listed one was chosen.
      const otherAccount = accs.find((acc) => acc.account_id !== source);
      if (secondAccount && otherAccount) {
        setTransferDest((prev) => (listed(prev) && prev !== source ? prev : otherAccount.account_id));
      }
      await loadTransactions(selected);
    }
  };

  const loadAccounts = async () => {
    // The public demo hides account records, so nothing may request them there.
    if (demoReads !== "allowed") return;
    // Show only what the API returns. If the load fails, say so instead of
    // inventing accounts in the browser.
    let accs: BankAccount[];
    setAccountsLoaded(false);
    try {
      accs = await latestAccounts((signal) => api.fetchFintechAccounts({ signal }));
    } catch (err: unknown) {
      if (isAbortError(err)) return;
      setAccounts([]);
      setAccountsLoadError(err instanceof Error ? err.message : "Failed to fetch fintech accounts");
      setAccountsLoaded(true);
      return;
    }
    await showAccounts(accs);
  };

  const retryAccounts = () => {
    if (!recheck()) void loadAccounts();
  };

  useEffect(() => {
    let isMounted = true;
    void (async () => {
      await Promise.resolve();
      if (isMounted) {
        await loadAccounts();
      }
    })();
    return () => {
      isMounted = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [demoReads]);

  // 1. KYC Verification
  const handleVerifyKYC = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSuccessMsg(null);
    setLoading(true);

    try {
      const res = await verifyFintechKYC({
        customer_id: kycCustomerId,
        full_name: kycFullName,
        date_of_birth: kycDob,
        tax_id_masked: kycDocNum,
        monthly_income: parseFloat(kycIncome) || 0.0,
      });
      setKycResult(res);
      setSuccessMsg(
        `KYC Verification Result: ${res.status} (Assigned Tier: ${res.assigned_tier}, Daily Limit: ${formatMoney(res.daily_transfer_limit, "USD")}).`
      );
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "KYC verification failed");
    } finally {
      setLoading(false);
    }
  };

  // 2. Open Account
  const handleCreateAccount = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSuccessMsg(null);
    setLoading(true);

    try {
      const accId = `ACC-FT-${randomDigits(3)}`;
      const randomIban = `US${randomDigits(18)}`;
      const newAcc: BankAccount = {
        account_id: accId,
        account_holder: newHolder,
        email: newEmail,
        iban: randomIban,
        bic_swift: "CHASUS33XXX",
        currency: newCurrency,
        balance: parseFloat(newInitialBalance) || 0.0,
        account_type: newType,
        kyc_tier: kycResult?.assigned_tier || "TIER_1_BASIC",
        is_active: true,
      };

      const res = await api.createFintechAccount(newAcc);
      // Keep the created account visible even if the follow-up refresh fails.
      setAccounts((prev) => [...prev.filter((a) => a.account_id !== res.account_id), res]);
      selectAccount(res.account_id);
      setSuccessMsg(
        `Bank Account ${res.account_id} created with initial balance ${formatMoney(res.balance, res.currency)}.`
      );
      try {
        const updated = await latestAccounts((signal) => api.fetchFintechAccounts({ signal }));
        await showAccounts(updated);
      } catch (refreshErr: unknown) {
        if (!isAbortError(refreshErr)) {
          setAccountsLoaded(true);
          setAccountsLoadError(refreshErr instanceof Error ? refreshErr.message : "Failed to refresh accounts");
        }
      }
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Account creation failed");
    } finally {
      setLoading(false);
    }
  };

  // 3. Execute Transfer
  const handleExecuteTransfer = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSuccessMsg(null);
    setLoading(true);

    try {
      const amt = parseFloat(transferAmount);
      if (isNaN(amt) || amt <= 0) {
        throw new Error("Enter a valid positive transfer amount");
      }
      if (transferSource === transferDest) {
        throw new Error("Source and destination accounts must be distinct");
      }

      const res = await api.executeFintechTransfer(
        {
          source_account_id: transferSource,
          destination_account_id: transferDest,
          amount: amt,
        },
        transferDefect ? transferDefect : undefined
      );

      setLastTransferResult(res);
      setSuccessMsg(
        `Transfer ${res.transaction_id} SETTLED: ${formatMoney(amt, res.currency)} transferred from ${transferSource} to ${transferDest}.`
      );

      // Refresh accounts & ledger
      await loadAccounts();
      // The account shown now, which may not be the one shown when the transfer was sent.
      if (chosenAccountId.current) {
        await loadTransactions(chosenAccountId.current);
      }
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Transfer execution failed");
    } finally {
      setLoading(false);
    }
  };

  // 4. Submit SWIFT pain.001 Transfer
  const handleSwiftTransfer = async (e?: React.FormEvent) => {
    if (e) e.preventDefault();
    setError(null);
    setSuccessMsg(null);
    setSwiftSignInPrompt(null);
    setLoading(true);

    try {
      const amt = parseFloat(swiftAmount);
      if (isNaN(amt) || amt <= 0) throw new Error("Enter valid SWIFT amount");

      const res = await submitFintechSwiftTransfer({
        message_id: swiftMsgId,
        instruction_id: `INST-${Date.now()}`,
        debtor_name: SWIFT_DEBTOR.name,
        debtor_iban: debtorIban,
        debtor_agent_bic: SWIFT_DEBTOR.bic,
        creditor_name: SWIFT_CREDITOR.name,
        creditor_iban: creditorIban,
        creditor_agent_bic: SWIFT_CREDITOR.bic,
        instructed_amount: amt,
        instructed_currency: swiftCurrency,
      });

      setSwiftResult(res);
      setSuccessMsg(
        `Simulated SWIFT message processed: Status ${String(res.status)}, Amount ${swiftCurrency} ${amt}.`
      );
    } catch (err: unknown) {
      if (isStaffAuthError(err)) {
        setSwiftSignInPrompt(staffSignInMessage("A SWIFT transfer", err.status));
        return;
      }
      setError(err instanceof Error ? err.message : "SWIFT processing failed");
    } finally {
      setLoading(false);
    }
  };

  // 5. Evaluate Fraud Risk
  const handleEvaluateFraud = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSuccessMsg(null);
    setLoading(true);

    try {
      const amt = parseFloat(fraudAmount);
      const vel = parseInt(fraudVelocity, 10);

      const res = await evaluateFintechFraud(
        {
          account_id: fraudAccountId,
          amount: amt,
          transactions_in_last_minute: vel,
          origin_country: fraudOrigin,
          destination_country: fraudDest,
        },
        fraudDefect ? fraudDefect : undefined
      );

      setFraudResult(res);
      setSuccessMsg(
        `Fraud Evaluation: Risk Score ${res.risk_score}/100 • Verdict: ${res.action}.`
      );
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Fraud evaluation failed");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="domain-view fintech-view" data-testid="fintech-view">
      {/* Banner */}
      <section className="domain-banner" data-testid="fintech-banner">
        <div className="domain-banner-header">
          <div className="domain-badge-group">
            <span className="domain-pill" style={{ background: "var(--primary-glow)", color: "var(--blue-text)", border: "1px solid var(--border-highlight)" }}>
              💳 FINTECH & DIGITAL BANKING SUT
            </span>
            <span className="domain-standard-tag">Double-Entry Ledger • ISO 20022-inspired SWIFT • Simulated KYC/AML • Fraud 2FA</span>
          </div>
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={retryAccounts}
            disabled={demoReads === "checking" || demoReads === "hidden"}
            title={demoReads === "hidden" ? "Account records are hidden in the public demo" : undefined}
            data-testid="fintech-refresh-btn"
          >
            🔄 Refresh Accounts
          </button>
        </div>
        <p className="domain-desc">
          Execute realistic FinTech workflows: Customer KYC verification & AML screening, multi-currency bank account management,
          atomic double-entry fund transfers, pain.001-inspired SWIFT messages in JSON, and a rule-based fraud check on request.
        </p>
        <details data-testid="fintech-glossary" style={{ marginTop: "8px", fontSize: "13px", color: "var(--text-secondary)" }}>
          <summary style={{ cursor: "pointer", color: "var(--text-primary)" }}>What do these banking terms mean?</summary>
          <dl style={{ marginTop: "6px", display: "grid", gridTemplateColumns: "max-content 1fr", gap: "4px 12px" }}>
            {FINTECH_GLOSSARY.map(([term, meaning]) => (
              <React.Fragment key={term}>
                <dt style={{ fontWeight: 600, color: "var(--text-primary)" }}>{term}</dt>
                <dd style={{ margin: 0 }}>{meaning}</dd>
              </React.Fragment>
            ))}
          </dl>
        </details>
      </section>

      {/* Global Alerts */}
      {error && (
        <StatusBanner tone="danger" testId="fintech-error-banner">
          {error}
        </StatusBanner>
      )}

      {successMsg && !error && (
        <StatusBanner tone="success" testId="fintech-success-banner">
          {successMsg}
        </StatusBanner>
      )}

      <div className="domain-grid">
        {/* LEFT COLUMN: KYC Onboarding & Double-Entry Transfers */}
        <div className="domain-card-column">
          {/* KYC Onboarding Card */}
          <section className="form-card" data-testid="kyc-onboarding-card">
            <div className="card-header-styled">
              <span className="step-num">1</span>
              <div>
                <h3>Customer KYC & AML Identity Verification</h3>
                <p className="subtext">Local rules on synthetic names: check identity and sanctions flags, then set the daily limit tier</p>
              </div>
            </div>

            <form onSubmit={(e) => void handleVerifyKYC(e)} data-testid="kyc-form">
              <div className="form-group mb-2">
                <label htmlFor="ft-kyc-custid">Customer Identifier</label>
                <input
                  id="ft-kyc-custid"
                  type="text"
                  value={kycCustomerId}
                  onChange={(e) => setKycCustomerId(e.target.value)}
                  required
                  data-testid="input-kyc-customer-id"
                />
              </div>
              <div className="form-row">
                <div className="form-group flex-1">
                  <label htmlFor="ft-kyc-name">Full Customer Name</label>
                  <input
                    id="ft-kyc-name"
                    type="text"
                    value={kycFullName}
                    onChange={(e) => setKycFullName(e.target.value)}
                    required
                    data-testid="input-kyc-name"
                  />
                </div>
                <div className="form-group flex-1">
                  <label htmlFor="ft-kyc-income">Verified Monthly Income ($)</label>
                  <input
                    id="ft-kyc-income"
                    type="number"
                    step="100"
                    value={kycIncome}
                    onChange={(e) => setKycIncome(e.target.value)}
                    required
                    data-testid="input-kyc-income"
                  />
                </div>
              </div>

              <div className="form-row">
                <div className="form-group flex-1">
                  <label htmlFor="ft-kyc-dob">Date of Birth</label>
                  <input
                    id="ft-kyc-dob"
                    type="date"
                    value={kycDob}
                    onChange={(e) => setKycDob(e.target.value)}
                    required
                    data-testid="input-kyc-dob"
                  />
                </div>
                <div className="form-group flex-1">
                  <label htmlFor="ft-kyc-doc">Identity Document #</label>
                  <input
                    id="ft-kyc-doc"
                    type="text"
                    value={kycDocNum}
                    onChange={(e) => setKycDocNum(e.target.value)}
                    required
                    data-testid="input-kyc-doc"
                  />
                </div>
              </div>

              <button
                type="submit"
                className="btn btn-primary btn-block"
                disabled={loading}
                data-testid="submit-kyc-btn"
              >
                {loading ? "Verifying..." : "🛡️ Run Simulated KYC Check"}
              </button>
            </form>

            {/* KYC Result Pill Box */}
            {kycResult && (
              <div className="status-box mt-4" data-testid="kyc-result-box">
                <div className="status-box-header">
                  <span
                    className={`status-pill ${kycResult.status === "APPROVED" ? "status-pill-online" : "status-pill-offline"}`}
                    data-testid="kyc-status-badge"
                  >
                    STATUS: {kycResult.status}
                  </span>
                  <span className="status-pill status-pill-online" data-testid="kyc-tier-badge">
                    {kycResult.assigned_tier}
                  </span>
                </div>
                <div className="patient-meta-grid mt-2">
                  <div>
                    <span className="meta-label">Daily Transfer Limit:</span>
                    <strong data-testid="kyc-daily-limit" style={{ color: "var(--primary-hover)" }}>
                      {formatMoney(kycResult.daily_transfer_limit, "USD")} / day
                    </strong>
                  </div>
                  <div>
                    <span className="meta-label">Sanctions (simulated):</span>
                    <strong
                      data-testid="kyc-sanctions-badge"
                      style={{ color: kycResult.pep_sanctions_cleared ? "var(--success-text)" : "var(--danger-strong-text)" }}
                    >
                      {kycResult.pep_sanctions_cleared ? "CLEARED" : "WATCHLIST MATCH"}
                    </strong>
                  </div>
                </div>
              </div>
            )}
          </section>

          {/* Double-Entry Fund Transfer */}
          <section className="form-card mt-4" data-testid="fund-transfer-card">
            <div className="card-header-styled">
              <span className="step-num">2</span>
              <div>
                <h3>Atomic Double-Entry Ledger Transfer</h3>
                <p className="subtext">Execute atomic credit/debit with strict balance & KYC limit verification</p>
              </div>
            </div>

            <form onSubmit={(e) => void handleExecuteTransfer(e)} data-testid="transfer-form">
              <div className="form-row">
                <div className="form-group flex-1">
                  <label htmlFor="ft-source-acc">Source Account (Debit)</label>
                  <select
                    id="ft-source-acc"
                    value={transferSource}
                    onChange={(e) => setTransferSource(e.target.value)}
                    data-testid="select-transfer-source"
                  >
                    {accounts.map((a) => (
                      <option key={a.account_id} value={a.account_id}>
                        {a.account_id} ({a.account_holder} • {formatMoney(a.balance, a.currency)})
                      </option>
                    ))}
                  </select>
                </div>
                <div className="form-group flex-1">
                  <label htmlFor="ft-dest-acc">Destination Account (Credit)</label>
                  <select
                    id="ft-dest-acc"
                    value={transferDest}
                    onChange={(e) => setTransferDest(e.target.value)}
                    data-testid="select-transfer-dest"
                  >
                    {accounts.map((a) => (
                      <option key={a.account_id} value={a.account_id}>
                        {a.account_id} ({a.account_holder} • {formatMoney(a.balance, a.currency)})
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              <div className="form-group">
                <label htmlFor="ft-transfer-amount">Transfer Amount ({accounts.find((a) => a.account_id === transferSource)?.currency ?? "source account currency"})</label>
                <input
                  id="ft-transfer-amount"
                  type="number"
                  step="0.01"
                  value={transferAmount}
                  onChange={(e) => setTransferAmount(e.target.value)}
                  required
                  data-testid="input-transfer-amount"
                />
              </div>

              {/* Defect injection hook */}
              <div className="defect-hook-box">
                <label htmlFor="ft-transfer-defect" className="defect-label">
                  🧪 QA Ledger Defect Hook:
                </label>
                <select
                  id="ft-transfer-defect"
                  value={transferDefect}
                  onChange={(e) => setTransferDefect(e.target.value)}
                  data-testid="select-transfer-defect"
                  {...writeActionProps(readOnlyDemoShell)}
                  aria-describedby={defectsOff ? "ft-transfer-defect-off" : undefined}
                >
                  <option value="">None (Enforce Atomic Double-Entry)</option>
                  <option value="DEF-FT-001">
                    DEF-FT-001: Race Condition Double Debit (Balance goes negative)
                  </option>
                  <option value="DOUBLE_DEBIT_RACE">
                    DOUBLE_DEBIT_RACE (DEF-FT-001)
                  </option>
                  <option value="DEF-FT-003">
                    DEF-FT-003: KYC Tier Limit Bypass (Exceeds daily allowance)
                  </option>
                  <option value="KYC_TIER_LIMIT_BYPASS">
                    KYC_TIER_LIMIT_BYPASS (DEF-FT-003)
                  </option>
                </select>
                {defectsOff && <DefectSwitchOffNote id="ft-transfer-defect-off" />}
              </div>

              <button
                type="submit"
                className="btn btn-primary btn-block"
                {...writeActionProps(readOnlyDemo, loading || accounts.length < 2)}
                data-testid="submit-transfer-btn"
              >
                {loading ? "Settling..." : "💸 Execute Double-Entry Transfer"}
              </button>
            </form>

            {/* Transfer Result Banner */}
            {lastTransferResult && (
              <div className="status-box mt-4" data-testid="transfer-result-box">
                <div className="status-box-header">
                  <span className="status-pill status-pill-online" data-testid="transfer-txn-id">
                    TXN: {lastTransferResult.transaction_id}
                  </span>
                  <span className="status-pill status-pill-online">
                    STATUS: {lastTransferResult.status}
                  </span>
                </div>
                <div className="patient-meta-grid mt-2">
                  <div>
                    <span className="meta-label">Amount:</span>
                    <strong style={{ color: "var(--primary-hover)" }}>
                      {formatMoney(lastTransferResult.amount, lastTransferResult.currency)}
                    </strong>
                  </div>
                  <div>
                    <span className="meta-label">Source New Balance:</span>
                    <strong>{formatMoney(lastTransferResult.source_new_balance, lastTransferResult.currency)}</strong>
                  </div>
                  <div>
                    <span className="meta-label">Dest New Balance:</span>
                    <strong style={{ color: "var(--success-text)" }}>{formatMoney(lastTransferResult.dest_new_balance, lastTransferResult.currency)}</strong>
                  </div>
                </div>
              </div>
            )}
          </section>
        </div>

        {/* RIGHT COLUMN: Account Overview, ISO 20022, and Fraud Engine */}
        <div className="domain-card-column">
          {/* Account Overview Cards */}
          <section className="form-card" data-testid="accounts-overview-card">
            <div className="card-header-styled">
              <span className="step-num">3</span>
              <div>
                <h3>Bank Account Overview & Balances</h3>
                <p className="subtext">Multi-currency demand deposit accounts and statement inspection</p>
              </div>
            </div>

            {demoWrites && (
              <DemoNote what="Opening accounts and moving money between them work here; the SWIFT message stays off." />
            )}
            {demoReads === "hidden" && (
              <HiddenInDemoNotice testId="fintech-accounts-hidden">
                This public site does not send account records to visitors. The KYC check and the fraud check still work.
              </HiddenInDemoNotice>
            )}
            {(demoReads === "checking" || (demoReads === "allowed" && !accountsLoaded)) && (
              <LoadingSkeleton rows={3} label="Loading accounts…" testId="accounts-loading" />
            )}
            {(demoReads === "unknown" || (demoReads === "allowed" && accountsLoadError)) && (
              <div data-testid="accounts-unavailable">
                <LoadError
                  title="Accounts unavailable"
                  message={demoReads === "unknown" ? HEALTH_CHECK_FAILED : accountsLoadError ?? ""}
                  onRetry={retryAccounts}
                  testId="accounts-load-error"
                />
              </div>
            )}
            {accountsLoaded && !accountsLoadError && accounts.length === 0 && (
              <p className="text-secondary text-sm mt-1" data-testid="accounts-empty">
                No accounts yet. Open one with the form below.
              </p>
            )}
            <div className="account-cards-grid mt-2" data-testid="accounts-list">
              {accounts.map((acc) => (
                <div
                  key={acc.account_id}
                  className={`account-summary-card ${selectedAccountId === acc.account_id ? "selected-account" : ""}`}
                  role="button"
                  tabIndex={0}
                  aria-pressed={selectedAccountId === acc.account_id}
                  onClick={() => selectAccount(acc.account_id)}
                  onKeyDown={onActivationKey(() => selectAccount(acc.account_id))}
                  data-testid={`account-card-${acc.account_id}`}
                >
                  <div className="account-header">
                    <strong data-testid="account-id">{acc.account_id}</strong>
                    <span className="status-badge badge-active">{acc.account_type}</span>
                  </div>
                  <div className="account-holder-name">{acc.account_holder}</div>
                  <div className="account-iban" data-testid="account-iban">
                    IBAN: <code>{acc.iban}</code>
                  </div>
                  <div className="account-balance-line">
                    <span className="account-balance" data-testid="account-balance">
                      {formatMoney(acc.balance, acc.currency)}
                    </span>
                    <span className="status-pill status-pill-online">{acc.kyc_tier}</span>
                  </div>
                </div>
              ))}
            </div>

            {/* Account Statement & Transaction History */}
            {selectedAccountId && (
              <FinTechStatementView
                selectedAccountId={selectedAccountId}
                transactions={transactions}
                transactionsLoading={transactionsLoading}
                transactionsError={transactionsError}
                onRetry={() => void loadTransactions(selectedAccountId)}
              />
            )}

            {/* Quick Create Account Form */}
            <form onSubmit={(e) => void handleCreateAccount(e)} className="mt-4" data-testid="quick-create-account-form">
              <h4>Open New Synthetic Account</h4>
              <div className="form-row mt-2">
                <div className="form-group flex-1">
                  <label htmlFor="ft-acc-holder">Account Holder</label>
                  <input
                    id="ft-acc-holder"
                    type="text"
                    value={newHolder}
                    onChange={(e) => setNewHolder(e.target.value)}
                    required
                    data-testid="input-new-holder"
                  />
                </div>
                <div className="form-group flex-1">
                  <label htmlFor="ft-acc-email">Holder Email</label>
                  <input
                    id="ft-acc-email"
                    type="email"
                    value={newEmail}
                    onChange={(e) => setNewEmail(e.target.value)}
                    required
                    data-testid="input-new-email"
                  />
                </div>
              </div>

              <div className="form-row">
                <div className="form-group flex-1">
                  <label htmlFor="ft-acc-currency">Currency</label>
                  <select
                    id="ft-acc-currency"
                    value={newCurrency}
                    onChange={(e) => setNewCurrency(e.target.value)}
                    data-testid="select-new-currency"
                  >
                    <option value="USD">USD</option>
                    <option value="EUR">EUR</option>
                    <option value="GBP">GBP</option>
                  </select>
                </div>
                <div className="form-group flex-1">
                  <label htmlFor="ft-acc-type">Account Type</label>
                  <select
                    id="ft-acc-type"
                    value={newType}
                    onChange={(e) => setNewType(e.target.value)}
                    data-testid="select-new-type"
                  >
                    <option value="CHECKING">CHECKING</option>
                    <option value="SAVINGS">SAVINGS</option>
                    <option value="ESCROW">ESCROW</option>
                  </select>
                </div>
                <div className="form-group flex-1">
                  <label htmlFor="ft-acc-balance">Initial Balance ($)</label>
                  <input
                    id="ft-acc-balance"
                    type="number"
                    step="50"
                    value={newInitialBalance}
                    onChange={(e) => setNewInitialBalance(e.target.value)}
                    required
                    data-testid="input-new-balance"
                  />
                </div>
              </div>

              <button
                type="submit"
                className="btn btn-secondary btn-block mt-2"
                {...writeActionProps(readOnlyDemo, loading)}
                data-testid="submit-new-account-btn"
              >
                + Provision New Account
              </button>
            </form>
          </section>

          {/* SWIFT / ISO 20022 pain.001 Initiation */}
          <section className="form-card mt-4" data-testid="swift-iso20022-card">
            <div className="card-header-styled">
              <span className="step-num">4</span>
              <div>
                <h3>SWIFT Credit Transfer (pain.001-inspired JSON)</h3>
                <p className="subtext">Sends a simulated cross-border payment message</p>
              </div>
            </div>

            <form onSubmit={(e) => void handleSwiftTransfer(e)} data-testid="swift-form">
              <div className="form-group">
                <label htmlFor="ft-swift-msg">Message ID</label>
                <input
                  id="ft-swift-msg"
                  type="text"
                  value={swiftMsgId}
                  onChange={(e) => setSwiftMsgId(e.target.value)}
                  required
                  data-testid="input-swift-msg"
                />
              </div>

              <div className="form-row">
                <div className="form-group flex-1">
                  <label htmlFor="ft-debtor-iban">Debtor IBAN (min 15 chars)</label>
                  <input
                    id="ft-debtor-iban"
                    type="text"
                    value={debtorIban}
                    onChange={(e) => setDebtorIban(e.target.value)}
                    required
                    data-testid="input-debtor-iban"
                  />
                </div>
                <div className="form-group flex-1">
                  <label htmlFor="ft-creditor-iban">Creditor IBAN (min 15 chars)</label>
                  <input
                    id="ft-creditor-iban"
                    type="text"
                    value={creditorIban}
                    onChange={(e) => setCreditorIban(e.target.value)}
                    required
                    data-testid="input-creditor-iban"
                  />
                </div>
              </div>

              <div className="form-row">
                <div className="form-group flex-1">
                  <label htmlFor="ft-swift-amount">Instructed Amount</label>
                  <input
                    id="ft-swift-amount"
                    type="number"
                    step="100"
                    value={swiftAmount}
                    onChange={(e) => setSwiftAmount(e.target.value)}
                    required
                    data-testid="input-swift-amount"
                  />
                </div>
                <div className="form-group flex-1">
                  <label htmlFor="ft-swift-currency">Currency</label>
                  <select
                    id="ft-swift-currency"
                    value={swiftCurrency}
                    onChange={(e) => setSwiftCurrency(e.target.value as SwiftCurrency)}
                    data-testid="select-swift-currency"
                  >
                    <option value="USD">USD - US Dollar</option>
                    <option value="EUR">EUR - Euro</option>
                    <option value="GBP">GBP - British Pound</option>
                  </select>
                </div>
              </div>

              <button
                type="submit"
                className="btn btn-secondary btn-block"
                {...writeActionProps(readOnlyDemoShell, loading)}
                data-testid="submit-swift-btn"
              >
                {loading ? "Transmitting..." : "🌐 Submit pain.001.001.09 Message"}
              </button>
            </form>

            {swiftSignInPrompt && (
              <div className="mt-4">
                <StaffSignIn
                  message={swiftSignInPrompt}
                  onSignedIn={async () => {
                    await handleSwiftTransfer();
                    // The session is now the QA engineer: show that user's accounts.
                    void loadAccounts();
                  }}
                  onCancel={() => setSwiftSignInPrompt(null)}
                  testIdPrefix="fintech-staff-signin"
                />
              </div>
            )}

            {swiftResult && (
              <div className="status-box mt-4" data-testid="swift-result-box">
                <div className="status-box-header">
                  <span className="status-pill status-pill-online" data-testid="swift-status">
                    {String(swiftResult.status)}
                  </span>
                  <span className="status-pill status-pill-online">
                    {String(swiftResult.iso_standard)}
                  </span>
                </div>
                <div className="mt-2 text-sm text-secondary">
                  Instruction ID: <code data-testid="swift-instruction-id">{String(swiftResult.instruction_id)}</code>
                </div>
              </div>
            )}
          </section>

          {/* Real-time Fraud & 2FA Engine */}
          <section className="form-card mt-4" data-testid="fraud-engine-card">
            <div className="card-header-styled">
              <span className="step-num">5</span>
              <div>
                <h3>Rule-Based Fraud & 2FA Risk Check</h3>
                <p className="subtext">Checks one transaction on request: amount, velocity and country rules</p>
              </div>
            </div>

            <form onSubmit={(e) => void handleEvaluateFraud(e)} data-testid="fraud-form">
              <div className="form-group mb-2">
                <label htmlFor="ft-fraud-account">Monitored Account</label>
                <select
                  id="ft-fraud-account"
                  value={fraudAccountId}
                  onChange={(e) => setFraudAccountId(e.target.value)}
                  data-testid="select-fraud-account"
                >
                  {demoReads !== "allowed" && <option value={fraudAccountId}>{fraudAccountId} (sample ID)</option>}
                  {accounts.map((a) => (
                    <option key={a.account_id} value={a.account_id}>
                      {a.account_id} ({a.account_holder})
                    </option>
                  ))}
                </select>
              </div>
              <div className="form-row">
                <div className="form-group flex-1">
                  <label htmlFor="ft-fraud-amount">Transaction Amount ($)</label>
                  <input
                    id="ft-fraud-amount"
                    type="number"
                    value={fraudAmount}
                    onChange={(e) => setFraudAmount(e.target.value)}
                    required
                    data-testid="input-fraud-amount"
                  />
                </div>
                <div className="form-group flex-1">
                  <label htmlFor="ft-fraud-velocity">Txns In Last Minute</label>
                  <input
                    id="ft-fraud-velocity"
                    type="number"
                    value={fraudVelocity}
                    onChange={(e) => setFraudVelocity(e.target.value)}
                    required
                    data-testid="input-fraud-velocity"
                  />
                </div>
              </div>

              <div className="form-row">
                <div className="form-group flex-1">
                  <label htmlFor="ft-fraud-origin">Origin Country Code</label>
                  <input
                    id="ft-fraud-origin"
                    type="text"
                    value={fraudOrigin}
                    onChange={(e) => setFraudOrigin(e.target.value)}
                    required
                    data-testid="input-fraud-origin"
                  />
                </div>
                <div className="form-group flex-1">
                  <label htmlFor="ft-fraud-dest">Destination Country Code</label>
                  <input
                    id="ft-fraud-dest"
                    type="text"
                    value={fraudDest}
                    onChange={(e) => setFraudDest(e.target.value)}
                    required
                    data-testid="input-fraud-dest"
                  />
                </div>
              </div>

              {/* Defect injection hook */}
              <div className="defect-hook-box">
                <label htmlFor="ft-fraud-defect" className="defect-label">
                  🧪 QA Fraud Defect Hook:
                </label>
                <select
                  id="ft-fraud-defect"
                  value={fraudDefect}
                  onChange={(e) => setFraudDefect(e.target.value)}
                  data-testid="select-fraud-defect"
                  {...writeActionProps(readOnlyDemoShell)}
                  aria-describedby={defectsOff ? "ft-fraud-defect-off" : undefined}
                >
                  <option value="">None (Enforce Risk Rules)</option>
                  <option value="DEF-FT-004">
                    DEF-FT-004: Fraud Velocity Limit Bypass (Allows high burst attacks)
                  </option>
                  <option value="FRAUD_VELOCITY_BYPASS">
                    FRAUD_VELOCITY_BYPASS (DEF-FT-004)
                  </option>
                </select>
                {defectsOff && <DefectSwitchOffNote id="ft-fraud-defect-off" />}
              </div>

              <button
                type="submit"
                className="btn btn-primary btn-block"
                disabled={loading}
                data-testid="submit-fraud-btn"
              >
                {loading ? "Evaluating..." : "🚨 Evaluate Transaction Risk"}
              </button>
            </form>

            {fraudResult && (
              <div className="status-box mt-4" data-testid="fraud-result-box">
                <div className="status-box-header">
                  <span className="status-pill status-pill-online">
                    Risk Score: <strong data-testid="fraud-risk-score">{fraudResult.risk_score}</strong>/100
                  </span>
                  <span
                    className={`status-pill ${
                      fraudResult.action === "ALLOW"
                        ? "status-pill-online"
                        : fraudResult.action === "CHALLENGE_2FA"
                        ? "status-pill-pending"
                        : "status-pill-offline"
                    }`}
                    data-testid="fraud-action-verdict"
                  >
                    VERDICT: {fraudResult.action}
                  </span>
                </div>
                {fraudResult.detected_anomalies.length > 0 && (
                  <div className="mt-2">
                    <span className="meta-label">Detected Anomalies:</span>
                    <ul className="text-sm mt-1" style={{ paddingLeft: "18px", color: "var(--warning-text)" }}>
                      {fraudResult.detected_anomalies.map((anom) => (
                        <li key={anom}>{anom}</li>
                      ))}
                    </ul>
                  </div>
                )}
              </div>
            )}
          </section>
        </div>
      </div>
    </div>
  );
}

/** FinTech view inside its own error boundary, so a render crash stays in this tab. */
export function FinTechView(props: { readOnlyDemo?: boolean }) {
  return (
    <ErrorBoundary name="FinTech">
      <FinTechViewInner {...props} />
    </ErrorBoundary>
  );
}

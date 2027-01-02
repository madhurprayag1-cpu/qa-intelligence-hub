import { ApiError } from "../api";
import type { BankAccount, LedgerTransaction, LedgerTransferReceipt } from "../types";
import { loadDemo, roundHalfUp2, saveDemo } from "./demoStore";

/**
 * Browser-only FinTech demo for the read-only public site: the main journey
 * (open accounts, transfer money between them, see balances and the ledger)
 * on a tab-only copy. Rules mirror backend/app/routers/fintech.py and
 * domains/fintech/models.py; tests/api/test_demo_fintech_parity.py compares
 * them with the real API. Synthetic values only; nothing leaves the tab.
 */

const KEY = "fintech";

interface Store {
  accounts: BankAccount[]; // oldest first
  transactions: LedgerTransaction[]; // oldest first
}
const empty = (): Store => ({ accounts: [], transactions: [] });
const read = () => loadDemo<Store>(KEY, empty);
const write = (s: Store) => saveDemo(KEY, s);

const bad = (message: string, status = 422) => new ApiError("http", message, { status, detail: message });

const CURRENCIES = ["USD", "EUR", "GBP", "CHF", "JPY"];
const ACCOUNT_TYPES = ["CHECKING", "SAVINGS", "ESCROW", "INVESTMENT"];
const TIERS = ["TIER_1_BASIC", "TIER_2_VERIFIED", "TIER_3_ENHANCED"];
/** Daily limit per KYC tier in the account's own currency; null is no limit (routers/fintech.py). */
const TIER_LIMITS: Record<string, number | null> = { TIER_1_BASIC: 1000, TIER_2_VERIFIED: 25000, TIER_3_ENHANCED: null };
const MAX_AMOUNT = 1e12; // NUMERIC(14, 2): 12 whole digits

const hex = (bytes: number) => Array.from(crypto.getRandomValues(new Uint8Array(bytes)), (b) => b.toString(16).padStart(2, "0")).join("").toUpperCase();

export function demoCreateAccount(body: BankAccount): BankAccount {
  if (!/^ACC-[A-Z0-9-]{3,16}$/.test(body.account_id ?? "")) throw bad("account_id: String should match pattern '^ACC-[A-Z0-9\\-]{3,16}$'");
  if (typeof body.iban !== "string" || !body.iban) throw bad("iban: Field required");
  if (typeof body.bic_swift !== "string" || body.bic_swift.length < 8 || body.bic_swift.length > 11) throw bad("bic_swift: String should have between 8 and 11 characters");
  if (typeof body.account_holder !== "string" || body.account_holder.length < 2) throw bad("account_holder: String should have at least 2 characters");
  if (typeof body.email !== "string") throw bad("email: Field required");
  if (!CURRENCIES.includes(body.currency)) throw bad("currency: Input should be 'USD', 'EUR', 'GBP', 'CHF' or 'JPY'");
  if (!ACCOUNT_TYPES.includes(body.account_type)) throw bad("account_type: Input should be 'CHECKING', 'SAVINGS', 'ESCROW' or 'INVESTMENT'");
  if (!TIERS.includes(body.kyc_tier)) throw bad("kyc_tier: Input should be 'TIER_1_BASIC', 'TIER_2_VERIFIED' or 'TIER_3_ENHANCED'");
  if (typeof body.balance !== "number" || !(body.balance >= 0) || body.balance >= MAX_AMOUNT) throw bad("balance: Input should be greater than or equal to 0");
  const s = read();
  if (s.accounts.some((a) => a.account_id === body.account_id)) throw bad(`Bank account '${body.account_id}' already exists.`, 409);
  if (s.accounts.some((a) => a.iban === body.iban)) throw bad("That IBAN is already in use.", 409);
  const account: BankAccount = { ...body, balance: roundHalfUp2(body.balance), is_active: body.is_active ?? true };
  s.accounts.push(account);
  write(s);
  return account;
}

/** Newest first, like GET /fintech/accounts. */
export function demoListAccounts(): BankAccount[] {
  return [...read().accounts].reverse();
}

export function demoListTransactions(accountId: string): LedgerTransaction[] {
  const s = read();
  if (!s.accounts.some((a) => a.account_id === accountId)) throw bad(`Bank account '${accountId}' not found.`, 404);
  return s.transactions
    .filter((t) => t.source_account_id === accountId || t.destination_account_id === accountId)
    .reverse();
}

interface TransferBody {
  source_account_id?: string | null;
  destination_account_id?: string | null;
  amount?: number | null;
  currency?: string | null;
}

const money = (n: number) => n.toFixed(2);
const cents2 = (n: number) => Math.round(n * 100);

export function demoTransfer(body: TransferBody): LedgerTransferReceipt {
  const { source_account_id: srcId, destination_account_id: dstId, amount } = body;
  if (typeof amount === "number" && (!Number.isFinite(amount) || amount >= MAX_AMOUNT || Math.abs(amount * 100 - Math.round(amount * 100)) > 1e-7)) {
    throw bad("amount: Input should have at most 2 decimal places and 12 whole digits");
  }
  if (!srcId || !dstId || amount === null || amount === undefined || amount <= 0) {
    throw bad("Invalid transfer parameters: source, destination, and positive amount required.");
  }
  if (srcId === dstId) throw bad("Source and destination accounts must be different.");
  const s = read();
  const source = s.accounts.find((a) => a.account_id === srcId);
  if (!source) throw bad(`Source account '${srcId}' not found.`, 404);
  const dest = s.accounts.find((a) => a.account_id === dstId);
  if (!dest) throw bad(`Destination account '${dstId}' not found.`, 404);
  for (const account of [source, dest]) {
    if (!account.is_active) throw bad(`Account '${account.account_id}' is inactive.`);
  }
  if (body.currency && body.currency.toUpperCase() !== source.currency) throw bad(`The source account holds ${source.currency}, not ${body.currency}.`);
  if (dest.currency !== source.currency) {
    throw bad(`The accounts hold different currencies (${source.currency} and ${dest.currency}). A transfer does not convert money.`);
  }

  const now = new Date();
  const midnight = Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate());
  const tierLimit = TIER_LIMITS[source.kyc_tier];
  const limit = tierLimit === undefined ? 1000 : tierLimit;
  if (limit !== null) {
    // Whole cents, so 512.07 + 0.07 + 487.86 is exactly 1000.00 as it is with the server's Decimal.
    const cents = (n: number) => Math.round(n * 100);
    const sentToday = s.transactions
      .filter((t) => t.source_account_id === srcId && t.status === "SETTLED" && Date.parse(t.created_at) >= midnight)
      .reduce((sum, t) => sum + cents(t.amount), 0) / 100;
    if (cents(sentToday) + cents(amount) > cents(limit)) {
      throw bad(
        `Transfer amount ${money(amount)} ${source.currency} plus ${money(sentToday)} ${source.currency} already sent today exceeds KYC daily limit of ${money(limit)} ${source.currency} for tier '${source.kyc_tier}'.`,
      );
    }
  }
  if (cents2(source.balance) < cents2(amount)) {
    throw bad(`Insufficient funds: available balance $${money(source.balance)} is less than transfer amount $${money(amount)}.`, 409);
  }

  source.balance = roundHalfUp2(source.balance - amount);
  dest.balance = roundHalfUp2(dest.balance + amount);
  const id = `TXN-${hex(8)}`;
  const iso = now.toISOString();
  s.transactions.push({
    transaction_id: id,
    source_account_id: srcId,
    destination_account_id: dstId,
    amount,
    currency: source.currency,
    description: `Transfer to ${dstId}`,
    status: "SETTLED",
    created_at: iso,
  });
  write(s);
  return {
    transaction_id: id,
    timestamp: iso,
    source_account_id: srcId,
    destination_account_id: dstId,
    amount,
    currency: source.currency,
    source_new_balance: source.balance,
    dest_new_balance: dest.balance,
    status: "SETTLED",
  };
}

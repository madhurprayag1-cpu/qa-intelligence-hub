import { createFintechAccount, executeFintechTransfer, fetchFintechAccounts, fetchFintechTransactions } from "../api";
import { demoCreateAccount, demoListAccounts, demoListTransactions, demoTransfer } from "./fintechDemo";

/** The FinTech account and ledger calls the view makes: the real API on a normal site. */
export const REAL_FINTECH_API = {
  createFintechAccount,
  executeFintechTransfer,
  fetchFintechAccounts,
  fetchFintechTransactions,
};

// The demo answers have the same fields as the server's; optional ones are typed loosely on the client.
const later = <T>(run: () => unknown) => Promise.resolve().then(run) as Promise<T>;

/** The same calls answered from the tab-only demo copy, for the read-only public site. Defect switches are ignored. */
export const DEMO_FINTECH_API: typeof REAL_FINTECH_API = {
  createFintechAccount: (a) => later(() => demoCreateAccount(a)),
  executeFintechTransfer: (b) => later(() => demoTransfer(b)),
  fetchFintechAccounts: () => later(() => demoListAccounts()),
  fetchFintechTransactions: (id) => later(() => demoListTransactions(id)),
};

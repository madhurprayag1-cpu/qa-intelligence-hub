import { beforeEach, expect, it } from "vitest";
import type { BankAccount } from "../types";
import { clearDemo } from "./demoStore";
import { demoCreateAccount, demoListAccounts, demoListTransactions, demoTransfer } from "./fintechDemo";
import scenarios from "./fintechScenarios.json";

type Obs = Record<string, unknown>;
type Step = Record<string, string | number | boolean>;
type Scenario = { name: string; steps: Step[]; expect: Obs[] };

const hex = (n: number) => Array.from({ length: n }, () => Math.floor(Math.random() * 16).toString(16)).join("").toUpperCase();
const digits = (n: number) => Array.from({ length: n }, () => Math.floor(Math.random() * 10)).join("");
const code = (err: unknown) => (err as { status?: number }).status ?? 0;

/** Runs the scenario on the demo and records what the real-API test records. */
function observe(sc: Scenario): Obs[] {
  const made: BankAccount[] = [];
  const indexOf = (id: string) => {
    const i = made.findIndex((a) => a.account_id === id);
    return i < 0 ? null : i;
  };
  return sc.steps.map((step) => {
    const op = String(step.op);
    try {
      if (op === "create") {
        const account = {
          account_id: (step.id as string | undefined) ?? `ACC-${hex(12)}`,
          iban: `US${digits(18)}`,
          bic_swift: (step.bic as string | undefined) ?? "CHASUS33XXX",
          account_holder: step.holder,
          email: "alex@example.org",
          account_type: step.type,
          currency: step.currency,
          balance: step.balance,
          kyc_tier: step.tier,
          is_active: (step.active as boolean | undefined) ?? true,
        } as BankAccount;
        if (typeof step.reuse_id === "number") account.account_id = made[step.reuse_id]!.account_id;
        if (typeof step.reuse_iban === "number") account.iban = made[step.reuse_iban]!.iban;
        const created = demoCreateAccount(account);
        made.push(account);
        return { op, code: 201, balance: created.balance, currency: created.currency, kyc_tier: created.kyc_tier, account_type: created.account_type, is_active: created.is_active };
      }
      if (op === "transfer") {
        const ids = made.map((a) => a.account_id);
        const pick = (i: number) => (i >= 0 ? ids[i]! : "ACC-NOPE-0000");
        const r = demoTransfer({
          source_account_id: pick(step.from as number),
          destination_account_id: pick(step.to as number),
          amount: step.amount as number,
          ...(step.currency ? { currency: step.currency as string } : {}),
        });
        return { op, code: 201, status: r.status, currency: r.currency, source_new_balance: r.source_new_balance, dest_new_balance: r.dest_new_balance };
      }
      if (op === "listacc") {
        const mine = demoListAccounts().map((a) => [indexOf(a.account_id), a.balance]);
        return { op, accounts: mine };
      }
      if (op === "txns") {
        const rows = demoListTransactions(made[step.account as number]!.account_id);
        return { op, transactions: rows.map((t) => [t.amount, indexOf(t.source_account_id), indexOf(t.destination_account_id), t.status]) };
      }
      throw new Error(op);
    } catch (err) {
      return { op, code: code(err) };
    }
  });
}

beforeEach(() => clearDemo("fintech"));

for (const sc of scenarios.scenarios as unknown as Scenario[]) {
  it(`demo gives the real API's answers: ${sc.name}`, () => {
    expect(observe(sc)).toEqual(sc.expect);
  });
}

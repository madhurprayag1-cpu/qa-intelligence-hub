import { beforeEach, expect, it } from "vitest";
import type { CdrToRate } from "../api";
import type { TelecomPlan, TelecomSubscriber } from "../types";
import { clearDemo } from "./demoStore";
import { demoCreateSubscriber, demoGetSubscriber, demoListCdrs, demoRateCdr, demoSimSwap, demoUpdateStatus } from "./telecomDemo";
import scenarios from "./telecomScenarios.json";

// Same plans as domains/telecom/factories.py PlanFactory.PLANS.
const PLANS: Record<string, TelecomPlan> = {
  "PLAN-5G-UNLIMITED": { plan_id: "PLAN-5G-UNLIMITED", name: "5G Ultra Unlimited Postpaid", plan_type: "postpaid", monthly_fee: 65, voice_minutes_included: 99999, sms_included: 99999, data_gb_included: 100, fup_threshold_gb: 150, overage_voice_per_min: 0, overage_data_per_mb: 0, roaming_enabled: true } as TelecomPlan,
  "PLAN-PREPAID-STARTER": { plan_id: "PLAN-PREPAID-STARTER", name: "Prepaid Starter 15GB", plan_type: "prepaid", monthly_fee: 25, voice_minutes_included: 500, sms_included: 500, data_gb_included: 15, fup_threshold_gb: 20, overage_voice_per_min: 0.1, overage_data_per_mb: 0.02, roaming_enabled: false } as TelecomPlan,
  "PLAN-IOT-FLEET": { plan_id: "PLAN-IOT-FLEET", name: "IoT Machine-to-Machine 500MB", plan_type: "iot_m2m", monthly_fee: 5, voice_minutes_included: 0, sms_included: 100, data_gb_included: 0.5, fup_threshold_gb: 1, overage_voice_per_min: 0.25, overage_data_per_mb: 0.05, roaming_enabled: false } as TelecomPlan,
};

const digits = (n: number) => Array.from({ length: n }, () => Math.floor(Math.random() * 10)).join("");
type Obs = Record<string, unknown>;
/** Runs a step and records what the real-API test records: the status code, plus chosen fields on success. */
function attempt(op: string, run: () => Obs): Obs {
  try {
    return { op, code: op === "create" ? 201 : 200, ...run() };
  } catch (err) {
    return { op, code: (err as { status?: number }).status ?? 0 };
  }
}

type Step = { op: string; target?: string; iccid?: string; imsi?: string; call_type?: string; zone?: string; duration_seconds?: number; bytes_transferred?: number; destination?: string };
type Scenario = { name: string; setup: { plan: string; balance: number; roaming: boolean; status: string }; steps: Step[]; expect: Obs[] };

function observe(sc: Scenario): Obs[] {
  const msisdn = `+1${digits(10)}`;
  const line: TelecomSubscriber = {
    subscriber_id: `SUB-${msisdn.slice(1)}`,
    msisdn,
    sim: { iccid: `8900101${digits(13)}`, imsi: `00101${digits(10)}` },
    plan: PLANS[sc.setup.plan]!,
    status: sc.setup.status,
    balance: sc.setup.balance,
    roaming_allowed: sc.setup.roaming,
  };
  const out = [attempt("create", () => {
    const r = demoCreateSubscriber(line);
    return { status: r.status, balance: r.balance };
  })];
  for (const step of sc.steps) {
    out.push(
      attempt(step.op, () => {
        if (step.op === "status") return { status: demoUpdateStatus(msisdn, step.target!).status };
        if (step.op === "swap") {
          const r = demoSimSwap(msisdn, { new_iccid: step.iccid!.replace("{D13}", digits(13)), new_imsi: step.imsi!.replace("{D10}", digits(10)) });
          return { status: r.status };
        }
        if (step.op === "rate") {
          const cdr = { cdr_id: `CDR-${digits(12)}`, msisdn, destination: step.destination!, call_type: step.call_type, zone: step.zone, duration_seconds: step.duration_seconds, bytes_transferred: step.bytes_transferred } as unknown as CdrToRate;
          const r = demoRateCdr(cdr);
          return { rated_amount: r.rated_amount, balance_remaining: r.balance_remaining, status: r.status };
        }
        if (step.op === "get") {
          const g = demoGetSubscriber(msisdn);
          return { status: g.status, imsi_masked: g.sim.imsi.endsWith("*********") && g.sim.imsi.length === 15, puk: g.sim.puk_code, balance: g.balance };
        }
        if (step.op === "cdrs") return { amounts: demoListCdrs(msisdn).map((c) => c.rated_amount) };
        throw new Error(step.op);
      }),
    );
  }
  return out;
}

beforeEach(() => clearDemo("telecom"));

for (const sc of (scenarios as { scenarios: Scenario[] }).scenarios) {
  it(`telecom demo gives the real API's answers: ${sc.name}`, () => {
    expect(observe(sc)).toEqual(sc.expect);
  });
}

it("an unknown line answers 404 everywhere", () => {
  expect(() => demoGetSubscriber("+19990000000")).toThrow("not found");
  expect(() => demoListCdrs("+19990000000")).toThrow("not found");
});

import { ApiError } from "../api";
import type { CdrHistoryItem, CdrToRate } from "../api";
import type { RateCDRResponse, TelecomSimSwapResult, TelecomSubscriber } from "../types";
import { loadDemo, roundHalfUp2, saveDemo } from "./demoStore";

/**
 * Browser-only telecom demo for the read-only public site: the main journey
 * (provision a line, look it up, change status, swap the SIM, rate a record)
 * on a tab-only copy. Rules mirror domains/telecom/models.py and
 * routers/telecom.py; tests/api/test_demo_telecom_parity.py compares them with
 * the real API. Defect switches are not simulated, as on the server's public demo.
 */

const KEY = "telecom";

interface Store {
  lines: Record<string, TelecomSubscriber>;
  cdrs: (CdrHistoryItem & { dedup: string })[];
}
const empty = (): Store => ({ lines: {}, cdrs: [] });
const read = () => loadDemo<Store>(KEY, empty);
const write = (s: Store) => saveDemo(KEY, s);

const bad = (message: string, status = 422) => new ApiError("http", message, { status, detail: message });
const notFound = (msisdn: string) => bad(`Subscriber ${msisdn} not found`, 404);

/** From domains/telecom/models.py SubscriptionStateMachine.ALLOWED_TRANSITIONS. */
export const ALLOWED_TRANSITIONS: Record<string, string[]> = {
  pending_activation: ["active", "cancelled"],
  active: ["suspended", "barred", "cancelled"],
  suspended: ["active", "cancelled", "barred"],
  barred: ["active", "terminated"],
  cancelled: ["terminated"],
  terminated: [],
};

const cleanIccid = (v: string) => v.replace(/ /g, "").trim();
function checkSim(iccid: string, imsi: string): { iccid: string; imsi: string } {
  const i = cleanIccid(iccid);
  const m = imsi.replace(/ /g, "").trim();
  if (i.length < 18 || i.length > 22 || !/^\d+$/.test(i)) throw bad("ICCID must be between 18 and 22 digits");
  if (m.length !== 15 || !/^\d+$/.test(m)) throw bad("IMSI must be exactly 15 digits");
  return { iccid: i, imsi: m };
}

export function demoCreateSubscriber(input: TelecomSubscriber): TelecomSubscriber {
  const msisdn = input.msisdn.trim();
  if (!msisdn.startsWith("+") || msisdn.length < 8 || !/^\d+$/.test(msisdn.slice(1))) {
    throw bad("MSISDN must follow E.164 international format (e.g. +14155550199)");
  }
  const sim = checkSim(input.sim.iccid, input.sim.imsi);
  const store = read();
  const line: TelecomSubscriber = {
    subscriber_id: input.subscriber_id || `SUB-${msisdn.replace("+", "")}`,
    msisdn,
    sim: { is_esim: false, is_active: true, puk_code: "12345678", ...input.sim, ...sim },
    plan: input.plan,
    status: input.status,
    balance: input.balance,
    minutes_used: 0,
    sms_used: 0,
    data_used_mb: 0,
    roaming_allowed: input.roaming_allowed,
    kyc_verified: true,
    created_at: new Date().toISOString(),
  };
  store.lines[msisdn] = line;
  write(store);
  return line;
}

export function demoGetSubscriber(msisdn: string): TelecomSubscriber {
  const line = read().lines[msisdn];
  if (!line) throw notFound(msisdn);
  // CPNI masking: the server never shows the full IMSI or the PUK code.
  const imsi = line.sim.imsi.length === 15 ? `${line.sim.imsi.slice(0, 6)}*********` : line.sim.imsi;
  return { ...line, sim: { ...line.sim, imsi, puk_code: "********" } };
}

export function demoListCdrs(msisdn: string): CdrHistoryItem[] {
  const store = read();
  if (!store.lines[msisdn]) throw notFound(msisdn);
  return store.cdrs
    .filter((c) => c.msisdn === msisdn)
    .slice()
    .reverse()
    .map((c) => ({ cdr_id: c.cdr_id, msisdn: c.msisdn, call_type: c.call_type, destination: c.destination, duration_seconds: c.duration_seconds, bytes_transferred: c.bytes_transferred, rated_amount: c.rated_amount, created_at: c.created_at }));
}

export function demoUpdateStatus(msisdn: string, target: string): TelecomSubscriber {
  const store = read();
  const line = store.lines[msisdn];
  if (!line) throw notFound(msisdn);
  if (!(target in ALLOWED_TRANSITIONS)) throw bad(`Input should be a valid subscription status: ${target}`);
  if (!ALLOWED_TRANSITIONS[line.status]?.includes(target)) {
    throw bad(`Illegal subscription state transition from '${line.status}' to '${target}'.`);
  }
  line.status = target;
  write(store);
  return line;
}

export function demoSimSwap(msisdn: string, body: { new_iccid: string; new_imsi: string }): TelecomSimSwapResult {
  const store = read();
  const line = store.lines[msisdn];
  if (!line) throw notFound(msisdn);
  const sim = checkSim(body.new_iccid, body.new_imsi);
  line.sim = { ...line.sim, ...sim, is_active: true };
  write(store);
  return {
    status: "SWAP_COMPLETED",
    new_iccid: body.new_iccid,
    old_iccid_deactivated: true,
    twin_sim_active: false,
  };
}

/** domains/telecom/models.py RatingEngine.rate_cdr. */
export function rateCdr(line: TelecomSubscriber, cdr: CdrToRate): number {
  const plan = line.plan;
  const type = String(cdr.call_type).toLowerCase();
  const zone = String(cdr.zone ?? "domestic").toLowerCase();
  const seconds = cdr.duration_seconds ?? 0;
  const bytes = cdr.bytes_transferred ?? 0;
  let amount = 0;
  if (type === "voice" || type === "roaming_voice") {
    const minutes = Math.floor((seconds + 59) / 60);
    if (type === "roaming_voice" || zone !== "domestic") {
      amount = minutes * (zone === "roaming_zone_1" ? 0.5 : 1.5);
    } else {
      const remaining = Math.max(0, (plan.voice_minutes_included ?? 500) - (line.minutes_used ?? 0));
      amount = minutes <= remaining ? 0 : (minutes - remaining) * (plan.overage_voice_per_min ?? 0.1);
    }
  } else if (type === "sms") {
    if (zone !== "domestic") amount = 0.25;
    else amount = Math.max(0, (plan.sms_included ?? 500) - (line.sms_used ?? 0)) > 0 ? 0 : 0.05;
  } else if (type === "data" || type === "roaming_data") {
    const mb = bytes / (1024 * 1024);
    if (type === "roaming_data" || zone !== "domestic") {
      amount = mb * (zone === "roaming_zone_1" ? 0.05 : 0.2);
    } else {
      const remainingMb = Math.max(0, (plan.data_gb_included ?? 20) * 1024 - (line.data_used_mb ?? 0));
      amount = mb <= remainingMb ? 0 : (mb - remainingMb) * (plan.overage_data_per_mb ?? 0.01);
    }
  }
  return roundHalfUp2(amount);
}

export function demoRateCdr(cdr: CdrToRate): RateCDRResponse {
  const store = read();
  const line = store.lines[cdr.msisdn];
  if (!line) throw notFound(cdr.msisdn);
  const type = String(cdr.call_type).toLowerCase();
  const zone = String(cdr.zone ?? "domestic").toLowerCase();
  const roaming = type === "roaming_voice" || type === "roaming_data" || zone !== "domestic";
  if (roaming && !line.roaming_allowed) {
    throw bad(`TEL-ERR-ROAMING-NOT-ALLOWED: Roaming not authorized for subscriber ${line.msisdn}`, 403);
  }
  const dedup = `${line.sim.imsi}:${cdr.destination}:${cdr.duration_seconds ?? 0}:${cdr.bytes_transferred ?? 0}`;
  if (store.cdrs.some((c) => c.dedup === dedup)) {
    throw bad("DUPLICATE_USAGE: an identical CDR was already rated within the deduplication window", 409);
  }
  if (store.cdrs.some((c) => c.cdr_id === cdr.cdr_id)) {
    throw bad(`DUPLICATE_USAGE: CDR ${cdr.cdr_id} has already been rated`, 409);
  }
  // The server stores these as 32-bit integers and answers 422 beyond that.
  const MAX_INT = 2_147_483_647;
  if ((cdr.duration_seconds ?? 0) > MAX_INT || (cdr.bytes_transferred ?? 0) > MAX_INT) {
    throw bad("Input should be less than or equal to 2147483647");
  }
  const charge = rateCdr(line, cdr);
  const balance = roundHalfUp2(line.balance - charge);
  if (type === "voice" || type === "roaming_voice") line.minutes_used = (line.minutes_used ?? 0) + Math.trunc((cdr.duration_seconds ?? 0) / 60);
  else if (type === "data" || type === "roaming_data") line.data_used_mb = roundHalfUp2((line.data_used_mb ?? 0) + roundHalfUp2((cdr.bytes_transferred ?? 0) / (1024 * 1024)));
  else if (type === "sms") line.sms_used = (line.sms_used ?? 0) + 1;
  line.balance = balance;
  store.cdrs.push({
    cdr_id: cdr.cdr_id,
    msisdn: line.msisdn,
    call_type: type,
    destination: cdr.destination,
    duration_seconds: cdr.duration_seconds ?? 0,
    bytes_transferred: cdr.bytes_transferred ?? 0,
    rated_amount: charge,
    created_at: new Date().toISOString(),
    dedup,
  });
  write(store);
  return { cdr_id: cdr.cdr_id, msisdn: line.msisdn, rated_amount: charge, billed: true, status: "RATED_AND_BILLED", balance_remaining: balance };
}

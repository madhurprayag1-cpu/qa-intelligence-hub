import React, { useEffect, useState } from "react";
import {
  ApiError,
  fetchTelecomPlans,
  isAbortError,
  type CdrHistoryItem,
  type CdrToRate,
} from "../api";
import type { ApiSchema } from "../apiContract";
import { useDemoReads } from "../hooks/useDemoReads";
import { useLatestRequest } from "../hooks/useLatestRequest";
import { LoadError, LoadingSkeleton } from "./DataState";
import { DefectSwitchOffNote } from "./HiddenInDemo";
import { useDemoWrites, useReadOnlyDemo, writeActionProps } from "./ReadOnlyDemoContext";
import { DemoNote } from "../demo/DemoNote";
import { DEMO_TELECOM_API, REAL_TELECOM_API } from "../demo/telecomApi";
import { StatusBanner } from "./SectionBanners";
import { ErrorBoundary } from "./ErrorBoundary";
import { TelecomPlansView } from "./TelecomPlansView";
import type {
  RateCDRResponse,
  TelecomPlan,
  TelecomSimSwapResult,
  TelecomSubscriber,
} from "../types";

type SubscriptionStatus = ApiSchema<"SubscriptionStatus">;

// Rating-form choices. The option values are the form's own (upper case); the
// third entry is the backend enum value sent in the CDR, so every choice is one
// the rating engine accepts.
const CDR_CALL_TYPE_OPTIONS = [
  ["DATA", "5G Mobile Data (Bytes)", "data"],
  ["VOICE", "Voice Call (Seconds)", "voice"],
  ["SMS", "SMS Message", "sms"],
  ["ROAMING_VOICE", "Roaming Voice Call", "roaming_voice"],
  ["ROAMING_DATA", "Roaming Mobile Data", "roaming_data"],
] as const satisfies ReadonlyArray<readonly [string, string, CdrToRate["call_type"]]>;

const CDR_ZONE_OPTIONS = [
  ["DOMESTIC", "Domestic", "domestic"],
  ["INTERNATIONAL", "International", "international"],
  ["ROAMING_ZONE_1", "Roaming Zone 1 (EU / North America)", "roaming_zone_1"],
  ["ROAMING_ZONE_2", "Roaming Zone 2 (Rest of world)", "roaming_zone_2"],
] as const satisfies ReadonlyArray<readonly [string, string, NonNullable<CdrToRate["zone"]>]>;

// The statuses that can follow each one: SubscriptionStateMachine.ALLOWED_TRANSITIONS in
// domains/telecom/models.py (kept equal by tests/unit/test_telecom_status_options.py).
const NEXT_SUBSCRIPTION_STATUSES: Record<SubscriptionStatus, readonly SubscriptionStatus[]> = {
  pending_activation: ["active", "cancelled"],
  active: ["suspended", "barred", "cancelled"],
  suspended: ["active", "barred", "cancelled"],
  barred: ["active", "terminated"],
  cancelled: ["terminated"],
  terminated: [],
};
const ALL_SUBSCRIPTION_STATUSES = Object.keys(NEXT_SUBSCRIPTION_STATUSES) as SubscriptionStatus[];

function nextSubscriptionStatuses(current: string): readonly SubscriptionStatus[] {
  const known = ALL_SUBSCRIPTION_STATUSES.find((status) => status === current);
  return known ? NEXT_SUBSCRIPTION_STATUSES[known] : ALL_SUBSCRIPTION_STATUSES;
}

/** The backend enum value for a form option value (falls back to the first option). */
function contractValue<T extends string>(options: ReadonlyArray<readonly [string, string, T]>, formValue: string): T {
  const match = options.find(([value]) => value === formValue) ?? options[0];
  if (!match) throw new Error("No options configured");
  return match[2];
}

/** History rows carry the backend's lower-case call type; data usage is shown in MB. */
function isDataUsage(callType: string): boolean {
  const normalized = callType.toLowerCase();
  return normalized === "data" || normalized === "roaming_data";
}

/** A number in [0, 1). Injectable so tests get the same identifiers on every run. */
export type RandomSource = () => number;

const cryptoRandom: RandomSource = () => (crypto.getRandomValues(new Uint32Array(1))[0] ?? 0) / 2 ** 32;

/** A whole number in [0, size) from the random source (clamped, so a source that returns 1 stays in range). */
function randomIndex(random: RandomSource, size: number): number {
  return Math.min(size - 1, Math.floor(random() * size));
}

function randomDigits(random: RandomSource, count: number): string {
  return Array.from({ length: count }, () => String(randomIndex(random, 10))).join("");
}

// NANP area codes: first digit 2-9, middle digit 0-8 (9 is kept for expansion),
// N11 service codes left out. 712 codes, so 71,200 fictional numbers below.
const AREA_CODES: readonly string[] = Array.from({ length: 800 }, (_, i) => String(200 + i)).filter(
  (code) => code[1] !== "9" && code.slice(1) !== "11",
);

/**
 * Synthetic, clearly fictional identifiers for one form, different per form.
 *
 * msisdn, iccid and imsi are each UNIQUE in telecom_subscribers, so one fixed
 * default made the second user's default Provision (or SIM swap) answer 409.
 * - MSISDN "+1 NXX 555 01XX": NANPA keeps 555-0100..0199 "reserved for
 *   entertainment/advertising" (nanpa.com/numbering/555-line-numbers, read
 *   2026-12-16; that this holds in every area code is an inference). "+" and
 *   11 digits, as Subscriber.validate_msisdn (domains/telecom/models.py) wants.
 * - IMSI "00101" + 10 digits: MCC 001 / MNC 01 is the "Test network" entry of
 *   the E.212 list (en.wikipedia.org/wiki/Mobile_country_code, read 2026-12-16).
 *   15 digits, as SIMCard.validate_imsi wants.
 * - ICCID "8900101" + 13 digits: assumption, the same test network after the
 *   "89" telecom prefix (no reserved ICCID range found). 20 digits; SIMCard
 *   accepts 18-22.
 */
function syntheticTelecomLine(random: RandomSource) {
  return {
    msisdn: `+1${AREA_CODES[randomIndex(random, AREA_CODES.length)] ?? "201"}55501${randomDigits(random, 2)}`,
    iccid: `8900101${randomDigits(random, 13)}`,
    imsi: `00101${randomDigits(random, 10)}`,
    swapIccid: `8900101${randomDigits(random, 13)}`,
    swapImsi: `00101${randomDigits(random, 10)}`,
  };
}

/** Generated lines tried per Provision before a 409 is shown (see the provision handler). */
const MAX_GENERATED_DRAWS = 3;

function TelecomViewInner({
  readOnlyDemo: readOnlyDemoProp,
  randomSource = cryptoRandom,
}: { readOnlyDemo?: boolean; randomSource?: RandomSource } = {}) {
  const readOnlyDemoShell = useReadOnlyDemo(readOnlyDemoProp);
  // On the confirmed read-only public site the main journey runs as a browser-only demo.
  const demoWrites = useDemoWrites() && readOnlyDemoProp === undefined;
  const readOnlyDemo = readOnlyDemoShell && !demoWrites;
  const { demoReads, recheck } = useDemoReads(readOnlyDemo);
  const defectsOff = demoWrites || demoReads === "hidden";
  // Real API, or the tab-only demo copy of it.
  const api = demoWrites ? DEMO_TELECOM_API : REAL_TELECOM_API;
  // Drawn per form instance (and again after a 409, see the provision handler);
  // what the user types replaces it.
  const [defaults, setDefaults] = useState(() => syntheticTelecomLine(randomSource));
  // State: Plans & Selection
  const [plans, setPlans] = useState<TelecomPlan[]>([]);
  const [selectedPlanId, setSelectedPlanId] = useState<string>("PLAN-5G-UNLIMITED");

  // State: Subscriber Provisioning
  const [msisdn, setMsisdn] = useState(defaults.msisdn);
  const [iccid, setIccid] = useState(defaults.iccid);
  const [imsi, setImsi] = useState(defaults.imsi);
  const [balance, setBalance] = useState("50.00");
  const [roamingAllowed, setRoamingAllowed] = useState(true);
  const [activeSubscriber, setActiveSubscriber] = useState<TelecomSubscriber | null>(null);

  // State: CPNI & Lifecycle
  const [chosenSubStatus, setChosenSubStatus] = useState("");
  const [cpniDefect, setCpniDefect] = useState<string>("");
  const [lifecycleDefect, setLifecycleDefect] = useState<string>("");

  // State: SIM Swap
  const [swapMsisdn, setSwapMsisdn] = useState(defaults.msisdn);
  const [swapNewIccid, setSwapNewIccid] = useState(defaults.swapIccid);
  const [swapNewImsi, setSwapNewImsi] = useState(defaults.swapImsi);
  const [swapDefect, setSwapDefect] = useState<string>("");
  const [swapResult, setSwapResult] = useState<TelecomSimSwapResult | null>(null);

  // State: CDR Generation & Rating
  const [cdrCallType, setCdrCallType] = useState("DATA");
  const [cdrDestination, setCdrDestination] = useState("+1-555-019-9999");
  const [cdrDurationSec, setCdrDurationSec] = useState("120");
  const [cdrBytes, setCdrBytes] = useState("52428800"); // 50 MB
  const [cdrZone, setCdrZone] = useState("DOMESTIC");
  const [cdrDefect, setCdrDefect] = useState<string>("");
  const [lastRatedCDR, setLastRatedCDR] = useState<RateCDRResponse | null>(null);
  const [cdrList, setCdrList] = useState<CdrHistoryItem[]>([]);

  // Status & Feedback
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);

  // List loads: failures are shown with a retry, never turned into empty lists.
  const [plansLoading, setPlansLoading] = useState(true);
  const [plansError, setPlansError] = useState<string | null>(null);
  const [cdrsLoading, setCdrsLoading] = useState(false);
  const [cdrsError, setCdrsError] = useState<string | null>(null);
  const latestPlans = useLatestRequest();
  const latestCdrs = useLatestRequest();
  const latestSubscriber = useLatestRequest();

  const loadPlans = async () => {
    setPlansLoading(true);
    setPlansError(null);
    try {
      const p = await latestPlans((signal) => fetchTelecomPlans({ signal }));
      setPlans(p);
      const [firstPlan] = p;
      if (firstPlan) {
        setSelectedPlanId((prev) => (prev && p.some((plan) => plan.plan_id === prev) ? prev : firstPlan.plan_id));
      }
      setPlansLoading(false);
    } catch (err: unknown) {
      if (isAbortError(err)) return;
      setPlansError(err instanceof Error ? err.message : "Failed to load telecom plans");
      setPlansLoading(false);
    }
  };

  const loadSubscriberCDRs = async (targetMsisdn: string) => {
    setCdrsLoading(true);
    setCdrsError(null);
    try {
      const cdrs = await latestCdrs((signal) => api.fetchTelecomSubscriberCDRs(targetMsisdn, { signal }));
      setCdrList(cdrs);
      setCdrsLoading(false);
    } catch (err: unknown) {
      if (isAbortError(err)) return;
      setCdrList([]);
      setCdrsError(err instanceof Error ? err.message : "Failed to fetch subscriber CDRs");
      setCdrsLoading(false);
    }
  };

  useEffect(() => {
    // Deferred one tick so the loader's state updates run outside the effect body.
    const timer = setTimeout(() => {
      void loadPlans();
    }, 0);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    // Plans that failed during an outage come back with the backend.
    if (!plansError || demoReads === "checking" || demoReads === "unknown") return;
    const timer = setTimeout(() => {
      void loadPlans();
    }, 0);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [demoReads]);

  const reloadPlans = () => {
    recheck();
    void loadPlans();
  };

  // 1. Provision Subscriber Line
  const handleProvisionSubscriber = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSuccessMsg(null);
    setLoading(true);

    try {
      const chosenPlan = plans.find((p) => p.plan_id === selectedPlanId) || {
        plan_id: selectedPlanId,
        name: "5G Unlimited Enterprise",
        plan_type: "enterprise",
        monthly_fee: 75.0,
        voice_minutes_included: 5000,
        sms_included: 5000,
        data_gb_included: 100,
        fup_threshold_gb: 100,
        overage_voice_per_min: 0.05,
        overage_data_per_mb: 0.01,
        roaming_enabled: true,
        throttle_speed_kbps: 128,
      };

      const buildSubscriber = (line: { msisdn: string; iccid: string; imsi: string }): TelecomSubscriber => {
        const cleanDigits = line.msisdn.replace(/\D/g, "");
        return {
          subscriber_id: cleanDigits ? `SUB-${cleanDigits}` : `SUB-${Date.now().toString().slice(-6)}`,
          msisdn: line.msisdn,
          sim: {
            iccid: line.iccid,
            imsi: line.imsi,
            is_esim: false,
            is_active: true,
            puk_code: "12345678",
          },
          plan: chosenPlan,
          status: "active",
          balance: parseFloat(balance) || 50.0,
          roaming_allowed: roamingAllowed,
        };
      };

      // The generated pool is finite (71,200 MSISDNs) and every identifier is
      // unique across all users, so an untouched generated line can still be
      // taken. Then draw a fresh one and try again, up to MAX_GENERATED_DRAWS
      // lines. A value the user typed is never replaced: its 409 is shown.
      let line = { msisdn, iccid, imsi };
      const generated = msisdn === defaults.msisdn && iccid === defaults.iccid && imsi === defaults.imsi;
      let res: TelecomSubscriber | undefined;
      for (let draw = 1; !res; draw += 1) {
        try {
          res = await api.createTelecomSubscriber(buildSubscriber(line));
        } catch (err: unknown) {
          const taken = err instanceof ApiError && err.status === 409;
          if (!(generated && taken && draw < MAX_GENERATED_DRAWS)) throw err;
          const fresh = syntheticTelecomLine(randomSource);
          line = { msisdn: fresh.msisdn, iccid: fresh.iccid, imsi: fresh.imsi };
          setDefaults(fresh);
          setMsisdn(fresh.msisdn);
          setIccid(fresh.iccid);
          setImsi(fresh.imsi);
        }
      }
      setActiveSubscriber(res);
      setSwapMsisdn(res.msisdn);
      setSuccessMsg(
        `Subscriber line ${res.msisdn} provisioned successfully on ${res.plan.name} ($${res.balance.toFixed(2)} balance).`
      );
      void loadSubscriberCDRs(res.msisdn);
    } catch (err: unknown) {
      setError(
        err instanceof Error ? err.message : "Subscriber provisioning failed"
      );
    } finally {
      setLoading(false);
    }
  };

  // 2. Fetch Profile & CPNI Privacy Verification
  const handleCheckCPNI = async () => {
    if (!activeSubscriber) return;
    setError(null);
    setSuccessMsg(null);
    setLoading(true);

    try {
      const res = await api.fetchTelecomSubscriber(
        activeSubscriber.msisdn,
        cpniDefect ? cpniDefect : undefined
      );
      setActiveSubscriber(res);
      if (res._diagnostic_trace) {
        setSuccessMsg("🚨 CPNI DIAGNOSTIC LEAK: Unmasked IMSI, ICCID, and PUK code exposed in diagnostic response!");
      } else if (res.sim.imsi.includes("*") && res.sim.puk_code?.includes("*")) {
        setSuccessMsg("🛡️ Numbers masked: the IMSI and the PUK code came back masked in this response.");
      } else {
        setError("Not masked: this response shows the full IMSI or PUK code.");
      }
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "CPNI lookup failed");
    } finally {
      setLoading(false);
    }
  };

  // Only statuses the API accepts for this line. DEF-TC-005 turns that rule off, so it offers all.
  const subStatusOptions =
    lifecycleDefect === "DEF-TC-005"
      ? ALL_SUBSCRIPTION_STATUSES
      : nextSubscriptionStatuses(activeSubscriber?.status ?? "active");
  const targetSubStatus =
    subStatusOptions.find((status) => status.toUpperCase() === chosenSubStatus) ?? subStatusOptions[0];

  // 3. Update Lifecycle Status
  const handleUpdateStatus = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeSubscriber || !targetSubStatus) {
      setError("Provision or select an active subscriber first.");
      return;
    }
    setError(null);
    setSuccessMsg(null);
    setLoading(true);

    try {
      const res = await api.updateTelecomSubscriberStatus(
        activeSubscriber.msisdn,
        targetSubStatus,
        lifecycleDefect ? lifecycleDefect : undefined
      );
      setActiveSubscriber(res);
      setSuccessMsg(`Subscriber ${res.msisdn} transitioned to status: ${res.status}.`);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Status transition failed");
    } finally {
      setLoading(false);
    }
  };

  // 4. SIM / eSIM Swap
  const handleSimSwap = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSuccessMsg(null);
    setLoading(true);

    try {
      const res = await api.executeTelecomSimSwap(
        swapMsisdn,
        { new_iccid: swapNewIccid, new_imsi: swapNewImsi },
        swapDefect ? swapDefect : undefined
      );

      setSwapResult(res);
      if (res.twin_sim_active) {
        setSuccessMsg("🚨 SIM SWAP RACE: Twin SIM cards active simultaneously on subscriber line!");
      } else {
        setSuccessMsg(`SIM Swap Completed for ${swapMsisdn}: Old ICCID deactivated, new ICCID activated.`);
      }

      // Refresh subscriber
      try {
        const updated = await latestSubscriber((signal) => api.fetchTelecomSubscriber(swapMsisdn, undefined, { signal }));
        setActiveSubscriber(updated);
      } catch (refreshErr: unknown) {
        if (!isAbortError(refreshErr)) {
          setError(
            `SIM swap done, but the subscriber could not be reloaded: ${
              refreshErr instanceof Error ? refreshErr.message : "unknown error"
            }`
          );
        }
      }
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "SIM swap failed");
    } finally {
      setLoading(false);
    }
  };

  // 5. Rate CDR Usage Record
  const handleRateCDR = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeSubscriber) {
      setError("Provision or select a subscriber line first.");
      return;
    }
    setError(null);
    setSuccessMsg(null);
    setLoading(true);

    try {
      const dur = parseInt(cdrDurationSec, 10);
      const bytes = parseInt(cdrBytes, 10);

      const cdrRecord: CdrToRate = {
        cdr_id: `CDR-${Date.now()}-${Math.floor(Math.random() * 1000)}`,
        msisdn: activeSubscriber.msisdn,
        destination: cdrDestination,
        call_type: contractValue(CDR_CALL_TYPE_OPTIONS, cdrCallType),
        zone: contractValue(CDR_ZONE_OPTIONS, cdrZone),
        duration_seconds: isNaN(dur) ? 0 : dur,
        bytes_transferred: isNaN(bytes) ? 0 : bytes,
      };

      const res = await api.rateTelecomCDR(
        cdrRecord,
        cdrDefect ? cdrDefect : undefined
      );

      setLastRatedCDR(res);
      setSuccessMsg(
        `CDR Rated & Billed: $${res.rated_amount.toFixed(2)} charged. Remaining balance: $${res.balance_remaining.toFixed(2)}.`
      );

      // Refresh balance & usage history
      setActiveSubscriber((prev) => (prev ? { ...prev, balance: res.balance_remaining } : prev));
      void loadSubscriberCDRs(activeSubscriber.msisdn);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "CDR rating failed");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="domain-view telecom-view" data-testid="telecom-view">
      {demoWrites && <DemoNote what="Provisioning a line, status changes, SIM swaps and CDR rating work here." />}
      {/* Banner */}
      <section className="domain-banner" data-testid="telecom-banner">
        <div className="domain-banner-header">
          <div className="domain-badge-group">
            <span className="domain-pill" style={{ background: "var(--info-bg)", color: "var(--info-text)", border: "1px solid var(--info-border)" }}>
              📡 TELECOM & 5G BSS/OSS SUT
            </span>
            <span className="domain-standard-tag">5G Tariffing • SIM/eSIM Swap • Rating Engine • CPNI Privacy</span>
          </div>
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={reloadPlans}
            data-testid="telecom-refresh-btn"
          >
            🔄 Reload Plans
          </button>
        </div>
        <p className="domain-desc">
          Execute realistic Telecom BSS/OSS workflows: 5G tariff plan selection, subscriber line provisioning,
          CPNI privacy masking, SIM/eSIM swaps with anti-cloning checks, CDR usage generation, and rating engine billing.
        </p>
      </section>

      {/* Global Alerts */}
      {error && (
        <StatusBanner tone="danger" testId="telecom-error-banner">
          {error}
        </StatusBanner>
      )}

      {successMsg && !error && (
        <StatusBanner tone="success" testId="telecom-success-banner">
          {successMsg}
        </StatusBanner>
      )}

      <div className="domain-grid">
        {/* LEFT COLUMN: 5G Plans & Subscriber Provisioning */}
        <div className="domain-card-column">
          {/* Plan Catalog */}
          <TelecomPlansView
            plans={plans}
            plansLoading={plansLoading}
            plansError={plansError}
            selectedPlanId={selectedPlanId}
            onSelectPlan={setSelectedPlanId}
            onRetry={reloadPlans}
          />

          {/* Line Provisioning Form */}
          <section className="form-card mt-4" data-testid="provisioning-section">
            <div className="card-header-styled">
              <span className="step-num">2</span>
              <div>
                <h3>Subscriber Line Provisioning</h3>
                <p className="subtext">Activate MSISDN with associated SIM ICCID and network IMSI</p>
              </div>
            </div>

            <form onSubmit={(e) => void handleProvisionSubscriber(e)} data-testid="provision-form">
              <div className="form-row">
                <div className="form-group flex-1">
                  <label htmlFor="tc-msisdn">Subscriber Phone (MSISDN)</label>
                  <input
                    id="tc-msisdn"
                    type="text"
                    value={msisdn}
                    onChange={(e) => setMsisdn(e.target.value)}
                    required
                    data-testid="input-msisdn"
                  />
                </div>
                <div className="form-group flex-1">
                  <label htmlFor="tc-balance">Initial Prepaid Balance ($)</label>
                  <input
                    id="tc-balance"
                    type="number"
                    step="5"
                    value={balance}
                    onChange={(e) => setBalance(e.target.value)}
                    required
                    data-testid="input-subscriber-balance"
                  />
                </div>
              </div>

              <div className="form-row">
                <div className="form-group flex-1">
                  <label htmlFor="tc-iccid">SIM Card ICCID (20 digits)</label>
                  <input
                    id="tc-iccid"
                    type="text"
                    value={iccid}
                    onChange={(e) => setIccid(e.target.value)}
                    required
                    data-testid="input-iccid"
                  />
                </div>
                <div className="form-group flex-1">
                  <label htmlFor="tc-imsi">Network IMSI (15 digits)</label>
                  <input
                    id="tc-imsi"
                    type="text"
                    value={imsi}
                    onChange={(e) => setImsi(e.target.value)}
                    required
                    data-testid="input-imsi"
                  />
                </div>
              </div>

              <div className="form-group mt-2">
                <label className="checkbox-label text-sm">
                  <input
                    type="checkbox"
                    checked={roamingAllowed}
                    onChange={(e) => setRoamingAllowed(e.target.checked)}
                    data-testid="checkbox-roaming"
                  />
                  Enable International Roaming Allowance
                </label>
              </div>

              <button
                type="submit"
                className="btn btn-primary btn-block mt-3"
                {...writeActionProps(readOnlyDemo, loading)}
                data-testid="submit-provision-btn"
              >
                {loading ? "Activating..." : "📱 Provision Line on 5G Core"}
              </button>
            </form>

            {/* Active Subscriber Profile Card */}
            {activeSubscriber && (
              <div className="status-box mt-4" data-testid="active-subscriber-card">
                <div className="status-box-header">
                  <span className="status-pill status-pill-online" data-testid="subscriber-msisdn">
                    MSISDN: {activeSubscriber.msisdn}
                  </span>
                  <span className="status-pill status-pill-online" data-testid="subscriber-status">
                    STATUS: {activeSubscriber.status}
                  </span>
                </div>
                <div className="patient-meta-grid mt-2">
                  <div>
                    <span className="meta-label">SIM IMSI:</span>
                    <strong data-testid="subscriber-imsi" style={{ color: "var(--primary-hover)" }}>
                      {activeSubscriber.sim?.imsi || "N/A"}
                    </strong>
                  </div>
                  <div>
                    <span className="meta-label">Available Balance:</span>
                    <strong data-testid="subscriber-balance" style={{ color: "var(--success-text)", fontSize: "16px" }}>
                      ${activeSubscriber.balance.toFixed(2)}
                    </strong>
                  </div>
                  <div>
                    <span className="meta-label">Active Plan:</span>
                    <span>{activeSubscriber.plan?.name}</span>
                  </div>
                  <div>
                    <span className="meta-label">Roaming Status:</span>
                    <span>{activeSubscriber.roaming_allowed ? "ALLOWED" : "BLOCKED"}</span>
                  </div>
                </div>

                {activeSubscriber._diagnostic_trace && (
                  <div className="alert alert-danger mt-3 text-xs" data-testid="cpni-leak-alert">
                    🚨 DEF-TC-006 CPNI LEAK DETECTED: Unmasked IMSI (
                    {String(activeSubscriber._diagnostic_trace.unmasked_imsi)}), ICCID (
                    {String(activeSubscriber._diagnostic_trace.unmasked_iccid)}), and PUK code exposed!
                  </div>
                )}
              </div>
            )}
          </section>
        </div>

        {/* RIGHT COLUMN: SIM Swap, CDR Rating, and CPNI Inspection */}
        <div className="domain-card-column">
          {/* CPNI & Lifecycle Section */}
          <section className="form-card" data-testid="cpni-lifecycle-section">
            <div className="card-header-styled">
              <span className="step-num">3</span>
              <div>
                <h3>CPNI Privacy & Subscription Lifecycle</h3>
                <p className="subtext">Verify privacy masking rules and transition subscriber status</p>
              </div>
            </div>

            <div className="form-row mt-2">
              <div className="form-group flex-1">
                <label htmlFor="tc-status-target">Target Subscription Status</label>
                <select
                  id="tc-status-target"
                  value={targetSubStatus?.toUpperCase() ?? ""}
                  onChange={(e) => setChosenSubStatus(e.target.value)}
                  data-testid="select-sub-status"
                >
                  {subStatusOptions.map((status) => (
                    <option key={status} value={status.toUpperCase()}>
                      {status.toUpperCase()}
                    </option>
                  ))}
                  {!targetSubStatus && <option value="">No further status</option>}
                </select>
              </div>
              <div className="form-group flex-1">
                <label htmlFor="tc-lifecycle-defect">QA FSM Defect</label>
                <select
                  id="tc-lifecycle-defect"
                  value={lifecycleDefect}
                  onChange={(e) => setLifecycleDefect(e.target.value)}
                  data-testid="select-lifecycle-defect"
                  {...writeActionProps(readOnlyDemoShell)}
                  aria-describedby={defectsOff ? "tc-lifecycle-defect-off" : undefined}
                >
                  <option value="">None (Strict FSM)</option>
                  <option value="DEF-TC-005">
                    DEF-TC-005: Illegal State Transition
                  </option>
                  <option value="INVALID_STATE_TRANSITION">
                    INVALID_STATE_TRANSITION (DEF-TC-005: Illegal State Transition; enum name, the API injects nothing)
                  </option>
                </select>
                {defectsOff && <DefectSwitchOffNote id="tc-lifecycle-defect-off" />}
              </div>
            </div>

            <div className="form-row mt-2">
              <button
                type="button"
                className="btn btn-secondary flex-1"
                onClick={(e) => void handleUpdateStatus(e)}
                {...writeActionProps(readOnlyDemo, loading || !activeSubscriber || !targetSubStatus)}
                data-testid="submit-transition-btn"
              >
                🔄 Apply State Transition
              </button>
              <button
                type="button"
                className="btn btn-secondary flex-1"
                onClick={() => void handleCheckCPNI()}
                {...writeActionProps(readOnlyDemo, loading || !activeSubscriber)}
                data-testid="inspect-cpni-btn"
              >
                🔍 Inspect CPNI Masking
              </button>
            </div>

            <div className="defect-hook-box mt-3">
              <label htmlFor="tc-cpni-defect" className="defect-label">
                🧪 QA CPNI Privacy Defect Hook:
              </label>
              <select
                id="tc-cpni-defect"
                value={cpniDefect}
                onChange={(e) => setCpniDefect(e.target.value)}
                data-testid="select-cpni-defect"
                {...writeActionProps(readOnlyDemoShell)}
                aria-describedby={defectsOff ? "tc-cpni-defect-off" : undefined}
              >
                <option value="">None (Standard CPNI Masking)</option>
                <option value="DEF-TC-006">
                  DEF-TC-006: CDR PII Unmasked Log (Expose full IMSI/PUK in trace)
                </option>
                <option value="DEF-TC-001">
                  DEF-TC-001: SIM Swap Race Condition (SIM swap defect, no effect on this check)
                </option>
                <option value="CDR_PII_UNMASKED_LOG">
                  CDR_PII_UNMASKED_LOG (DEF-TC-006: CDR PII Unmasked Log; enum name, the API injects nothing)
                </option>
              </select>
              {defectsOff && <DefectSwitchOffNote id="tc-cpni-defect-off" />}
            </div>
          </section>

          {/* SIM / eSIM Swap Engine */}
          <section className="form-card mt-4" data-testid="sim-swap-section">
            <div className="card-header-styled">
              <span className="step-num">4</span>
              <div>
                <h3>SIM / eSIM Swap Engine</h3>
                <p className="subtext">Transfer subscription to new SIM with anti-cloning deactivation</p>
              </div>
            </div>

            <form onSubmit={(e) => void handleSimSwap(e)} data-testid="sim-swap-form">
              <div className="form-group">
                <label htmlFor="tc-swap-phone">Target Subscriber Phone</label>
                <input
                  id="tc-swap-phone"
                  type="text"
                  value={swapMsisdn}
                  onChange={(e) => setSwapMsisdn(e.target.value)}
                  required
                  data-testid="input-swap-msisdn"
                />
              </div>

              <div className="form-row">
                <div className="form-group flex-1">
                  <label htmlFor="tc-swap-iccid">New Replacement ICCID</label>
                  <input
                    id="tc-swap-iccid"
                    type="text"
                    value={swapNewIccid}
                    onChange={(e) => setSwapNewIccid(e.target.value)}
                    required
                    data-testid="input-swap-iccid"
                  />
                </div>
                <div className="form-group flex-1">
                  <label htmlFor="tc-swap-imsi">New Replacement IMSI</label>
                  <input
                    id="tc-swap-imsi"
                    type="text"
                    value={swapNewImsi}
                    onChange={(e) => setSwapNewImsi(e.target.value)}
                    required
                    data-testid="input-swap-imsi"
                  />
                </div>
              </div>

              {/* Defect injection hook for swap */}
              <div className="defect-hook-box">
                <label htmlFor="tc-swap-defect" className="defect-label">
                  🧪 QA SIM Swap Defect Hook:
                </label>
                <select
                  id="tc-swap-defect"
                  value={swapDefect}
                  onChange={(e) => setSwapDefect(e.target.value)}
                  data-testid="select-swap-defect"
                  {...writeActionProps(readOnlyDemoShell)}
                  aria-describedby={defectsOff ? "tc-swap-defect-off" : undefined}
                >
                  <option value="">None (Deactivate Old SIM Immediately)</option>
                  <option value="DEF-TC-001">
                    DEF-TC-001: SIM Swap Race Condition (Leaves both SIMs active simultaneously)
                  </option>
                  <option value="DEF-TC-002">
                    DEF-TC-002: Fractional MB Overage Miscalculation (CDR rating defect, no effect on SIM swap)
                  </option>
                  <option value="SIM_SWAP_RACE">
                    SIM_SWAP_RACE (DEF-TC-001: SIM Swap Race Condition; enum name, the API injects nothing)
                  </option>
                </select>
                {defectsOff && <DefectSwitchOffNote id="tc-swap-defect-off" />}
              </div>

              <button
                type="submit"
                className="btn btn-secondary btn-block mt-2"
                {...writeActionProps(readOnlyDemo, loading)}
                data-testid="submit-swap-btn"
              >
                {loading ? "Swapping..." : "🔄 Execute SIM / eSIM Swap"}
              </button>
            </form>

            {swapResult && (
              <div className="status-box mt-3" data-testid="swap-result-box">
                <div className="status-box-header">
                  <span className="status-pill status-pill-online" data-testid="sim-swap-status">
                    STATUS: {swapResult.status}
                  </span>
                  <span className={`status-pill ${swapResult.twin_sim_active ? "status-pill-offline" : "status-pill-online"}`}>
                    {swapResult.twin_sim_active ? "🚨 TWIN SIM ACTIVE" : "✅ OLD SIM DEACTIVATED"}
                  </span>
                </div>
              </div>
            )}
          </section>

          {/* CDR Usage Generation & Rating Engine */}
          <section className="form-card mt-4" data-testid="cdr-rating-section">
            <div className="card-header-styled">
              <span className="step-num">5</span>
              <div>
                <h3>Call Detail Record (CDR) Rating & Billing</h3>
                <p className="subtext">Simulate network usage events and calculate tariff charges</p>
              </div>
            </div>

            <form onSubmit={(e) => void handleRateCDR(e)} data-testid="cdr-rating-form">
              <div className="form-row">
                <div className="form-group flex-1">
                  <label htmlFor="tc-cdr-type">Usage Event Type</label>
                  <select
                    id="tc-cdr-type"
                    value={cdrCallType}
                    onChange={(e) => setCdrCallType(e.target.value)}
                    data-testid="select-cdr-type"
                  >
                    {CDR_CALL_TYPE_OPTIONS.map(([value, label]) => (
                      <option key={value} value={value}>{label}</option>
                    ))}
                  </select>
                </div>
                <div className="form-group flex-1">
                  <label htmlFor="tc-cdr-zone">Rating Zone</label>
                  <select
                    id="tc-cdr-zone"
                    value={cdrZone}
                    onChange={(e) => setCdrZone(e.target.value)}
                    data-testid="select-cdr-zone"
                  >
                    {CDR_ZONE_OPTIONS.map(([value, label]) => (
                      <option key={value} value={value}>{label}</option>
                    ))}
                  </select>
                </div>
              </div>

              <div className="form-row">
                <div className="form-group flex-1">
                  <label htmlFor="tc-cdr-dest">Destination #</label>
                  <input
                    id="tc-cdr-dest"
                    type="text"
                    value={cdrDestination}
                    onChange={(e) => setCdrDestination(e.target.value)}
                    required
                    data-testid="input-cdr-destination"
                  />
                </div>
                {cdrCallType.includes("DATA") ? (
                  <div className="form-group flex-1">
                    <label htmlFor="tc-cdr-bytes">Bytes (e.g. 52428800 = 50MB)</label>
                    <input
                      id="tc-cdr-bytes"
                      type="number"
                      value={cdrBytes}
                      onChange={(e) => setCdrBytes(e.target.value)}
                      required
                      data-testid="input-cdr-bytes"
                    />
                  </div>
                ) : (
                  <div className="form-group flex-1">
                    <label htmlFor="tc-cdr-dur">Duration (Seconds)</label>
                    <input
                      id="tc-cdr-dur"
                      type="number"
                      value={cdrDurationSec}
                      onChange={(e) => setCdrDurationSec(e.target.value)}
                      required
                      data-testid="input-cdr-duration"
                    />
                  </div>
                )}
              </div>

              {/* Defect injection hook for CDR */}
              <div className="defect-hook-box">
                <label htmlFor="tc-cdr-defect" className="defect-label">
                  🧪 QA Billing Defect Hook:
                </label>
                <select
                  id="tc-cdr-defect"
                  value={cdrDefect}
                  onChange={(e) => setCdrDefect(e.target.value)}
                  data-testid="select-cdr-defect"
                  {...writeActionProps(readOnlyDemoShell)}
                  aria-describedby={defectsOff ? "tc-cdr-defect-off" : undefined}
                >
                  <option value="">None (Standard Rating Engine)</option>
                  <option value="DEF-TC-002">
                    DEF-TC-002: Fractional MB Overage Miscalculation (Rounds up to full GB)
                  </option>
                  <option value="CDR_OVERAGE_MISCALCULATION">
                    CDR_OVERAGE_MISCALCULATION (DEF-TC-002: Fractional MB Overage Miscalculation; enum name, the API injects nothing)
                  </option>
                  <option value="DEF-TC-003">
                    DEF-TC-003: Unauthorized Roaming Usage Leak (Bypass check)
                  </option>
                  <option value="UNAUTHORIZED_ROAMING_LEAK">
                    UNAUTHORIZED_ROAMING_LEAK (DEF-TC-003: Unauthorized Roaming Usage Leak; enum name, the API injects nothing)
                  </option>
                  <option value="DEF-TC-004">
                    DEF-TC-004: Double Billing Duplicate CDR Race (Bypass deduplication)
                  </option>
                  <option value="DOUBLE_BILLING_CDR_RACE">
                    DOUBLE_BILLING_CDR_RACE (DEF-TC-004: Double Billing Duplicate CDR Race; enum name, the API injects nothing)
                  </option>
                </select>
                {defectsOff && <DefectSwitchOffNote id="tc-cdr-defect-off" />}
              </div>

              <button
                type="submit"
                className="btn btn-primary btn-block mt-3"
                {...writeActionProps(readOnlyDemo, loading || !activeSubscriber)}
                data-testid="submit-cdr-btn"
              >
                {loading ? "Rating..." : "⚡ Rate CDR & Bill Account"}
              </button>
            </form>

            {/* CDR Rating Result */}
            {lastRatedCDR && (
              <div className="status-box mt-4" data-testid="cdr-result-box">
                <div className="status-box-header">
                  <span className="status-pill status-pill-online" data-testid="cdr-id">
                    CDR: {lastRatedCDR.cdr_id}
                  </span>
                  <span className="status-pill status-pill-online">
                    STATUS: {lastRatedCDR.status}
                  </span>
                </div>
                <div className="patient-meta-grid mt-2">
                  <div>
                    <span className="meta-label">Rated Charge:</span>
                    <strong data-testid="cdr-rated-amount" style={{ fontSize: "16px", color: "var(--primary-hover)" }}>
                      ${lastRatedCDR.rated_amount.toFixed(2)}
                    </strong>
                  </div>
                  <div>
                    <span className="meta-label">Remaining Balance:</span>
                    <strong data-testid="cdr-remaining-balance" style={{ fontSize: "16px", color: "var(--success-text)" }}>
                      ${lastRatedCDR.balance_remaining.toFixed(2)}
                    </strong>
                  </div>
                </div>
              </div>
            )}

            {/* Usage History Table */}
            {cdrsLoading && <LoadingSkeleton rows={2} label="Loading usage history…" testId="cdrs-loading" />}
            {cdrsError && activeSubscriber && (
              <LoadError
                title="Usage history unavailable"
                message={cdrsError}
                onRetry={() => void loadSubscriberCDRs(activeSubscriber.msisdn)}
                testId="cdrs-load-error"
              />
            )}
            {cdrList.length > 0 && (
              <div className="mt-4" data-testid="cdr-history-table-wrapper">
                <h4>Subscriber CDR Usage History ({cdrList.length})</h4>
                <div className="table-responsive mt-2">
                  <table className="data-table" data-testid="cdr-history-table">
                    <thead>
                      <tr>
                        <th>CDR ID</th>
                        <th>Type</th>
                        <th>Destination</th>
                        <th>Duration / Data</th>
                        <th>Rated Fee</th>
                      </tr>
                    </thead>
                    <tbody>
                      {cdrList.map((c) => (
                        <tr key={c.cdr_id}>
                          <td><code>{c.cdr_id}</code></td>
                          <td><span className="status-badge badge-active">{c.call_type}</span></td>
                          <td>{c.destination}</td>
                          <td>
                            {isDataUsage(c.call_type)
                              ? `${(c.bytes_transferred / (1024 * 1024)).toFixed(1)} MB`
                              : `${c.duration_seconds}s`}
                          </td>
                          <td><strong>${c.rated_amount.toFixed(2)}</strong></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}
          </section>
        </div>
      </div>
    </div>
  );
}

/** Telecom view inside its own error boundary, so a render crash stays in this tab. */
export function TelecomView(props: { readOnlyDemo?: boolean; randomSource?: RandomSource }) {
  return (
    <ErrorBoundary name="Telecom">
      <TelecomViewInner {...props} />
    </ErrorBoundary>
  );
}

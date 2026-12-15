// Contract tests between the UI and the backend's OpenAPI contract.
//
// 1. Type-level: the mocked responses below are declared with `satisfies`
//    against the generated types, so `npm run build` (tsc -b also checks test
//    files) fails when a mock no longer matches the backend contract.
// 2. Runtime: each mock is served through the real api.ts client, proving the
//    client passes the contract shape through and sends the documented
//    request bodies.
// 3. Type-level: the ContractMismatch helper really reports renames and type
//    clashes (expectTypeOf is checked by tsc, not at runtime).
//
// Mocks inside the view tests (App.test.tsx, components/*.test.tsx) belong to
// other files; new mocks for typed routes should be built from the fixtures
// here or declared with `satisfies ApiResponse<...>` the same way.
import { beforeEach, describe, expect, expectTypeOf, it } from "vitest";
import {
  createBooking,
  evaluateFintechFraud,
  fetchDefects,
  fetchEcommerceProducts,
  fetchFintechAccounts,
  fetchTelecomPlans,
  getBookingByReference,
  getPayment,
  logout,
  queryRAG,
  rateTelecomCDR,
  runRCA,
  updateEcommerceOrderStatus,
  updateTelecomSubscriberStatus,
  verifyFintechKYC,
  calculatePediatricDosage,
  executeTestRunner,
  validateEcommerceCart,
  type CartLine,
  type CdrHistoryItem,
  type CdrToRate,
} from "./api";
import type {
  ApiResponse,
  ApiResponseOr,
  ApiSchema,
  ContractMismatch,
  IsUntyped,
  WithDefaults,
} from "./apiContract";
import { jsonResponse, requestJsonBody, stubFetch } from "./test/fetchMock";

const TOKEN_KEY = "qa_auth_token";

beforeEach(() => {
  logout();
  window.localStorage.setItem(TOKEN_KEY, "contract-token");
});

// ---------------------------------------------------------------------------
// Mocked responses, each checked against the generated contract
// ---------------------------------------------------------------------------

const BOOKING = {
  id: 7,
  reference: "QAH-7K2P",
  flight_id: 101,
  passenger_name: "Ada Lovelace",
  passenger_email: "ada@example.com",
  seats: 1,
  base_fare: 120,
  ancillary_amount: 0,
  total_amount: 120,
  status: "CONFIRMED",
  ancillaries: null,
} satisfies ApiResponse<"/bookings", "post">;

const PAYMENT = {
  id: 3,
  booking_id: 7,
  amount: "120.00",
  currency: "EUR",
  method: "CREDIT_CARD",
  status: "SUCCEEDED",
  three_ds_required: false,
  three_ds_status: "NOT_REQUIRED",
  authorization_status: "AUTHORIZED",
  transaction_reference: "TX-1",
  provider_reference: null,
  failure_code: null,
  failure_reason: null,
  retry_count: 0,
} satisfies ApiResponse<"/payments/{booking_id}", "get">;

const DEFECTS = [
  {
    id: "DEF-001",
    name: "Overbooking",
    category: "inventory",
    affected_endpoint: "/bookings",
    description: "Seats can go negative.",
    how_to_reproduce: "Send X-Simulate-Defect.",
    expected_qa_detection: "Contract test",
    headers: { "X-Simulate-Defect": "DEF-001" },
  },
] satisfies ApiResponse<"/defects", "get">;

const BANK_ACCOUNTS = [
  {
    account_id: "ACC-1",
    account_holder: "Ada Lovelace",
    email: "ada@example.com",
    iban: "GB00TEST0000000000",
    bic_swift: "TESTGB2L",
    currency: "GBP",
    balance: 1500,
    account_type: "CHECKING",
    kyc_tier: "TIER_2_VERIFIED",
    is_active: true,
  },
] satisfies ApiResponse<"/fintech/accounts", "get">;

const KYC_RESULT = {
  customer_id: "CUST-1",
  full_name: "Ada Lovelace",
  assigned_tier: "TIER_2_VERIFIED",
  daily_transfer_limit: 10000,
  pep_sanctions_cleared: true,
  status: "APPROVED",
  review_reason: null,
} satisfies ApiResponse<"/fintech/kyc/verify", "post">;

const FRAUD_RESULT = {
  account_id: "ACC-1",
  risk_score: 12,
  action: "ALLOW",
  detected_anomalies: [],
} satisfies ApiResponse<"/fintech/fraud/evaluate", "post">;

const DOSAGE = {
  patient_id: "P-1",
  drug_name: "Amoxicillin",
  patient_weight_kg: 20,
  recommended_mg_per_kg: 25,
  single_dose_mg: 500,
  daily_total_mg: 1500,
  frequency_hours: 8,
  precision_verified: true,
  warning: null,
} satisfies ApiResponse<"/healthcare/dosage/calculate", "post">;

const PRODUCTS = [
  {
    sku: "SKU-ECOM-1001",
    name: "Headphones",
    category: "ELECTRONICS",
    price: 79.99,
    stock_quantity: 12,
    is_active: true,
    weight_kg: 0.4,
  },
] satisfies ApiResponse<"/ecommerce/products", "get">;

const PLAN = {
  plan_id: "PLAN-5G",
  name: "5G Unlimited",
  plan_type: "postpaid",
  monthly_fee: 49,
  voice_minutes_included: 1000,
  sms_included: 500,
  data_gb_included: 50,
  fup_threshold_gb: 100,
  overage_voice_per_min: 0.1,
  overage_data_per_mb: 0.01,
  roaming_enabled: true,
  throttle_speed_kbps: 512,
} satisfies ApiSchema<"DataPlan">;

const SUBSCRIBER = {
  subscriber_id: "SUB-1",
  msisdn: "306900000001",
  sim: {
    iccid: "8930000000000000001",
    imsi: "202010000000001",
    is_active: true,
    is_esim: false,
    pin_code: "0000",
    puk_code: "12345678",
  },
  plan: PLAN,
  status: "suspended",
  balance: 20,
  minutes_used: 0,
  sms_used: 0,
  data_used_mb: 0,
  roaming_allowed: false,
  kyc_verified: true,
} satisfies ApiResponse<"/telecom/subscribers/{msisdn}/status", "post">;

const RATED_CDR = {
  cdr_id: "CDR-1",
  msisdn: "306900000001",
  rated_amount: 0.5,
  billed: true,
  status: "RATED",
  balance_remaining: 19.5,
} satisfies ApiResponse<"/telecom/cdr/rate", "post">;

const TEST_RUN = {
  total_tests: 2,
  passed_tests: 2,
  failed_tests: 0,
  duration_ms: 40,
  mode: "simulated",
  persisted: false,
  results: [
    { id: "t1", name: "books a seat", layer: "api", status: "PASSED", duration_ms: 20 },
    { id: "t2", name: "rejects overbooking", layer: "api", status: "PASSED", duration_ms: 20 },
  ],
} satisfies ApiResponse<"/qa/test-runner/execute", "post">;

// ---------------------------------------------------------------------------
// Runtime: the client returns the contract shape unchanged
// ---------------------------------------------------------------------------

describe("typed routes return the contract shape", () => {
  const cases: Array<[string, unknown, () => Promise<unknown>]> = [
    ["createBooking", BOOKING, () =>
      createBooking({ flight_id: 101, passenger_name: "Ada Lovelace", passenger_email: "ada@example.com", seats: 1 })],
    ["getBookingByReference", BOOKING, () => getBookingByReference("QAH-7K2P")],
    ["getPayment", PAYMENT, () => getPayment(7)],
    ["fetchDefects", DEFECTS, () => fetchDefects()],
    ["fetchFintechAccounts", BANK_ACCOUNTS, () => fetchFintechAccounts()],
    ["verifyFintechKYC", KYC_RESULT, () =>
      verifyFintechKYC({
        customer_id: "CUST-1",
        full_name: "Ada Lovelace",
        date_of_birth: "1990-12-10",
        tax_id_masked: "***-**-1234",
        monthly_income: 5000,
      })],
    ["evaluateFintechFraud", FRAUD_RESULT, () =>
      evaluateFintechFraud({
        account_id: "ACC-1",
        amount: 10,
        origin_country: "GB",
        destination_country: "GB",
        transactions_in_last_minute: 1,
      })],
    ["calculatePediatricDosage", DOSAGE, () =>
      calculatePediatricDosage({
        patient_id: "P-1",
        drug_name: "Amoxicillin",
        patient_weight_kg: 20,
        recommended_mg_per_kg: 25,
        frequency_hours: 8,
      })],
    ["fetchEcommerceProducts", PRODUCTS, () => fetchEcommerceProducts()],
    ["fetchTelecomPlans", [PLAN], () => fetchTelecomPlans()],
    ["executeTestRunner", TEST_RUN, () => executeTestRunner({ layer: "api" })],
  ];

  it.each(cases)("%s", async (_name, body, call) => {
    stubFetch(() => jsonResponse(body));
    await expect(call()).resolves.toEqual(body);
  });
});

describe("request bodies keep their documented shape", () => {
  const sentBody = (fetchMock: ReturnType<typeof stubFetch>) =>
    requestJsonBody(fetchMock.mock.calls.at(-1)?.[1]);

  it("queryRAG sends only RAGQueryRequest fields (no `documents`)", async () => {
    const fetchMock = stubFetch(() => jsonResponse({ answer: "a", citations: [], groundedness_score: 1, provider: "mock" }));
    await queryRAG("refund policy?");
    const body = sentBody(fetchMock);
    expect(body).toEqual({ question: "refund policy?", query: "refund policy?" });
    expect(Object.keys(body as object).every((key) => RAG_QUERY_FIELDS.includes(key))).toBe(true);
  });

  it("runRCA sends error_message, logs and component", async () => {
    const fetchMock = stubFetch(() => jsonResponse({}));
    await runRCA("timeout in gateway", "payments");
    expect(sentBody(fetchMock)).toEqual({ error_message: "timeout in gateway", logs: "timeout in gateway", component: "payments" });
  });

  it("updateEcommerceOrderStatus sends OrderStatusUpdate", async () => {
    const fetchMock = stubFetch(() => jsonResponse({ order_id: "O-1", previous_status: "PENDING", new_status: "PAID" }));
    await updateEcommerceOrderStatus("O-1", "PAID");
    expect(sentBody(fetchMock)).toEqual({ status: "PAID" });
  });

  it("updateTelecomSubscriberStatus sends StatusTransitionRequest and returns the Subscriber", async () => {
    const fetchMock = stubFetch(() => jsonResponse(SUBSCRIBER));
    await expect(updateTelecomSubscriberStatus("306900000001", "suspended")).resolves.toEqual(SUBSCRIBER);
    expect(sentBody(fetchMock)).toEqual({ target_status: "suspended" });
  });

  it("rateTelecomCDR wraps the record as RateCDRRequest.cdr", async () => {
    const fetchMock = stubFetch(() => jsonResponse(RATED_CDR));
    const cdr: CdrToRate = {
      cdr_id: "CDR-1",
      msisdn: "306900000001",
      destination: "306900000002",
      call_type: "voice",
      zone: "domestic",
      duration_seconds: 60,
      bytes_transferred: 0,
    };
    await expect(rateTelecomCDR(cdr)).resolves.toEqual(RATED_CDR);
    expect(sentBody(fetchMock)).toEqual({ cdr });
    // The rating request has no `created_at`: the backend's record time is start_time.
    expect(sentBody(fetchMock)).not.toHaveProperty("cdr.created_at");
  });

  it("validateEcommerceCart sends CartItem lines without a `name` field", async () => {
    const fetchMock = stubFetch(() =>
      jsonResponse({ valid: true, items_count: 1, totals: { subtotal: 10, discount_amount: 0, shipping_cost: 0, tax_amount: 0, total_amount: 10 } }),
    );
    const line = { sku: "SKU-1", product_name: "Mug", quantity: 1, unit_price: 10 } satisfies CartLine;
    await validateEcommerceCart({ items: [line] });
    expect(sentBody(fetchMock)).toEqual({ items: [line] });
    expect(sentBody(fetchMock)).not.toHaveProperty("items.0.name");
  });
});

// Field names of RAGQueryRequest; a key outside this list would be drift.
const RAG_QUERY_FIELDS: string[] = ["domain", "k", "min_score", "query", "question"] satisfies Array<
  keyof ApiSchema<"RAGQueryRequest">
>;

// ---------------------------------------------------------------------------
// Type-level: the helpers catch drift (checked by tsc -b, no runtime effect)
// ---------------------------------------------------------------------------

describe("contract helpers", () => {
  it("report a renamed field", () => {
    type Mismatch = ContractMismatch<{ balance: number }, { available_balance: number }>;
    expectTypeOf<Mismatch>().toEqualTypeOf<"balance: not in the backend contract">();
  });

  it("report a type clash, also inside lists and nested objects", () => {
    expectTypeOf<ContractMismatch<{ amount: number }, { amount: string }>>().toEqualTypeOf<
      "amount: type does not match the contract"
    >();
    expectTypeOf<ContractMismatch<{ items: { qty: number }[] }, { items: { quantity: number }[] }>>().toEqualTypeOf<
      "items[].qty: not in the backend contract"
    >();
    expectTypeOf<ContractMismatch<{ plan: { fee: number } }, { plan: { fee: string } }>>().toEqualTypeOf<
      "plan.fee: type does not match the contract"
    >();
  });

  it("accept harmless differences and listed extra fields", () => {
    // string vs enum, optional vs required, undefined vs null
    expectTypeOf<
      ContractMismatch<{ status: string; note?: string }, { status: "OK" | "FAIL"; note: string | null }>
    >().toBeNever();
    expectTypeOf<ContractMismatch<{ name: string; sku: string }, { sku: string }, "name">>().toBeNever();
  });

  it("fall back to the hand-written type only while the route is untyped", () => {
    type Fallback = { hand_written: true };
    expectTypeOf<IsUntyped<unknown>>().toEqualTypeOf<true>();
    expectTypeOf<IsUntyped<{ [key: string]: unknown }[]>>().toEqualTypeOf<true>();
    expectTypeOf<IsUntyped<{ [key: string]: ApiSchema<"DataPlan"> }>>().toEqualTypeOf<false>();
    // /bookings/{booking_id} is typed now (BookingResponse): the generated type wins.
    expectTypeOf<ApiResponseOr<"/bookings/{booking_id}", "get", Fallback>>().toEqualTypeOf<
      ApiSchema<"BookingResponse">
    >();
    // /qa/tests is typed now: the generated type wins over the fallback.
    expectTypeOf<ApiResponseOr<"/qa/tests", "get", Fallback>>().toEqualTypeOf<ApiSchema<"QaTestPage">>();
    // /defects is typed: the generated type wins over the fallback.
    expectTypeOf<ApiResponseOr<"/defects", "get", Fallback>>().toEqualTypeOf<ApiSchema<"DefectSummary">[]>();
  });

  it("let request bodies omit fields that have a server default", () => {
    type Body = WithDefaults<ApiSchema<"RefundCreate">, "quantity" | "reason" | "sku">;
    expectTypeOf({ return_id: "R-1", order_id: "O-1", amount: 5 }).toExtend<Body>();
  });
});

describe("client types follow the generated contract (former drift)", () => {
  it("has no fields the backend does not define", () => {
    // Checked by tsc -b: each was hand-written drift before.
    expectTypeOf<"name" extends keyof CartLine ? true : false>().toEqualTypeOf<false>();
    expectTypeOf<"created_at" extends keyof CdrToRate ? true : false>().toEqualTypeOf<false>();
    expectTypeOf<Extract<keyof CdrHistoryItem, "zone" | "billed">>().toEqualTypeOf<never>();
    expectTypeOf<CdrHistoryItem>().toEqualTypeOf<ApiSchema<"CDRHistoryItem">>();
    expectTypeOf<Parameters<typeof queryRAG>>().toEqualTypeOf<[query: string]>();
  });
});

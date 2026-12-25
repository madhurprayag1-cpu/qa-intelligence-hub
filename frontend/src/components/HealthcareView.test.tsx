import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { at } from "../test/at";
import { jsonResponse, requestHeader, requestJsonBody, requestUrl, stubFetch } from "../test/fetchMock";
import type { HealthcareAppointment, HealthcarePatient, HealthcarePractitioner } from "../types";
import { HealthcareView } from "./HealthcareView";
import { READ_ONLY_DEMO_TITLE } from "./ReadOnlyDemoContext";

const SESSION = { access_token: "demo-token", user: { id: 1, email: "demo@example.org", name: "Demo", role: "tester" } };

const PATIENT: HealthcarePatient = {
  id: "MRN-1",
  gender: "female",
  name: [{ family: "Synthetic", given: ["Ada"] }],
  birthDate: "1990-01-01",
  ssn_masked: "***-**-6789",
  phone_masked: "***-***-2001",
};

const PRACTITIONERS: HealthcarePractitioner[] = [
  { id: "Practitioner/DR-CHEN-01", name: "Dr. Chen", specialty: "Paediatrics" },
  { id: "Practitioner/DR-ROSS-02", name: "Dr. Ross", specialty: "Cardiology" },
];

const APPOINTMENT: HealthcareAppointment = {
  id: "APPT-7",
  status: "booked",
  start: "2026-10-16T09:00:00Z",
  end: "2026-10-16T09:45:00Z",
  participant: [
    { actor: { reference: "Patient/MRN-1" }, status: "accepted" },
    { actor: { reference: "Practitioner/DR-CHEN-01" }, status: "accepted" },
  ],
};

const OBSERVATION = {
  id: "OBS-1",
  status: "final",
  code: { coding: [{ code: "8867-4", display: "Heart rate" }] },
  valueQuantity: { value: 72, unit: "beats/min" },
};

type Handler = (url: string, init?: RequestInit) => Response | undefined;

/** Not the public demo, so the records load; the forms must stay off through the read-only flag alone. */
const writableHealth: Handler = (url) =>
  url.endsWith("/health") ? jsonResponse({ status: "healthy", public_demo_read_only: false }) : undefined;

/** Routes the healthcare API: lists answer with the given data, anything unrouted 404s. */
function stubHealthcare(
  { patients = [PATIENT], practitioners = PRACTITIONERS, appointments = [] as HealthcareAppointment[] } = {},
  extra: Handler = () => undefined,
) {
  return stubFetch((url, init) => {
    const routed = extra(url, init);
    if (routed) return routed;
    const method = init?.method ?? "GET";
    if (url.endsWith("/auth/demo-session")) return jsonResponse(SESSION);
    if (method === "GET" && url.endsWith("/healthcare/patients")) return jsonResponse(patients);
    if (method === "GET" && url.endsWith("/healthcare/practitioners")) return jsonResponse(practitioners);
    if (method === "GET" && url.endsWith("/healthcare/appointments")) return jsonResponse(appointments);
    if (method === "GET" && url.includes("/healthcare/observations")) return jsonResponse([]);
    return jsonResponse({ detail: `unrouted ${method} ${url}` }, 404);
  });
}

function callsTo(fetchMock: ReturnType<typeof stubFetch>, method: string, path: string) {
  return fetchMock.mock.calls.filter(
    ([url, init]) => (init?.method ?? "GET") === method && requestUrl(url).includes(path),
  );
}

describe("HealthcareView loading and error states", () => {
  it("shows a loading skeleton until the clinical directory answers", async () => {
    stubHealthcare();

    render(<HealthcareView />);

    expect(screen.getByTestId("healthcare-loading")).toHaveAttribute("aria-busy", "true");
    expect(await screen.findByTestId("active-patient-card")).toBeInTheDocument();
    expect(screen.queryByTestId("healthcare-loading")).not.toBeInTheDocument();
  });

  it("lists the patients, practitioners and appointments the API returns", async () => {
    stubHealthcare({ appointments: [APPOINTMENT] });

    render(<HealthcareView />);

    expect(await screen.findByTestId("patient-name")).toHaveTextContent("Ada Synthetic");
    expect(screen.getByTestId("hipaa-status-badge")).toHaveTextContent("SSN MASKED");
    expect(screen.getByTestId("patient-ssn-masked")).toHaveTextContent("***-**-6789");
    expect(screen.getByTestId("select-practitioner")).toHaveValue("Practitioner/DR-CHEN-01");
    expect(within(screen.getByTestId("select-practitioner")).getAllByRole("option")).toHaveLength(2);
    const table = screen.getByTestId("appointments-table");
    expect(table).toHaveTextContent("APPT-7");
    expect(table).toHaveTextContent("DR-CHEN-01");
  });

  it("flags a patient whose SSN came back unmasked", async () => {
    stubHealthcare({ patients: [{ ...PATIENT, ssn_masked: "123-45-6789" }] });

    render(<HealthcareView />);

    expect(await screen.findByTestId("hipaa-status-badge")).toHaveTextContent("PHI LEAK DETECTED");
  });

  it("Retry for a failed list keeps the patient and practitioner chosen meanwhile", async () => {
    let appointmentsUp = false;
    const second: HealthcarePatient = { ...PATIENT, id: "MRN-2", name: [{ family: "Sample", given: ["Ben"] }] };
    const fetchMock = stubHealthcare({ patients: [PATIENT, second], appointments: [APPOINTMENT] }, (url) =>
      url.endsWith("/healthcare/appointments") && !appointmentsUp
        ? jsonResponse({ detail: "appointments down" }, 500)
        : undefined,
    );
    const user = userEvent.setup();

    render(<HealthcareView />);
    await screen.findByTestId("healthcare-load-error");
    await user.selectOptions(screen.getByTestId("select-enrolled-patient"), "MRN-2");
    await user.selectOptions(screen.getByTestId("select-practitioner"), "Practitioner/DR-ROSS-02");

    appointmentsUp = true;
    await user.click(screen.getByTestId("healthcare-load-error-retry"));

    expect(await screen.findByTestId("appointments-table")).toHaveTextContent("APPT-7");
    expect(screen.getByTestId("select-enrolled-patient")).toHaveValue("MRN-2");
    expect(screen.getByTestId("patient-name")).toHaveTextContent("Ben Sample");
    expect(screen.getByTestId("select-practitioner")).toHaveValue("Practitioner/DR-ROSS-02");
    const observationCalls = callsTo(fetchMock, "GET", "/healthcare/observations");
    expect(requestUrl(observationCalls.at(-1)?.[0] ?? "")).toContain("MRN-2");
  });

  it("shows which lists failed, keeps the others and retries on request", async () => {
    let practitionersUp = false;
    const fetchMock = stubHealthcare({}, (url, init) =>
      (init?.method ?? "GET") === "GET" && url.endsWith("/healthcare/practitioners") && !practitionersUp
        ? jsonResponse({ detail: "practitioner directory down" }, 500)
        : undefined,
    );
    const user = userEvent.setup();

    render(<HealthcareView />);

    const error = await screen.findByTestId("healthcare-load-error");
    expect(error).toHaveAttribute("role", "alert");
    expect(error).toHaveTextContent("Practitioners: practitioner directory down");
    expect(error).not.toHaveTextContent("Patients:");
    // The lists that loaded are shown, not replaced by an error.
    expect(screen.getByTestId("patient-name")).toHaveTextContent("Ada Synthetic");

    practitionersUp = true;
    await user.click(screen.getByTestId("healthcare-load-error-retry"));

    await waitFor(() => expect(screen.queryByTestId("healthcare-load-error")).not.toBeInTheDocument());
    expect(screen.getByTestId("select-practitioner")).toHaveValue("Practitioner/DR-CHEN-01");
    expect(callsTo(fetchMock, "GET", "/healthcare/practitioners")).toHaveLength(2);
  });

  it("shows an error with a retry when observations fail to load", async () => {
    stubHealthcare({}, (url) =>
      url.includes("/healthcare/observations") ? jsonResponse({ detail: "observation store offline" }, 503) : undefined,
    );

    render(<HealthcareView />);

    const error = await screen.findByTestId("observations-load-error");
    expect(error).toHaveTextContent("Observations unavailable");
    expect(error).toHaveTextContent("observation store offline");
    expect(screen.getByTestId("observations-load-error-retry")).toBeInTheDocument();
  });

  it("lists the observations recorded for the active patient", async () => {
    const fetchMock = stubHealthcare({}, (url) =>
      url.includes("/healthcare/observations") ? jsonResponse([OBSERVATION]) : undefined,
    );

    render(<HealthcareView />);

    const table = await screen.findByTestId("observations-table");
    expect(table).toHaveTextContent("8867-4");
    expect(table).toHaveTextContent("72 beats/min");
    expect(callsTo(fetchMock, "GET", "/healthcare/observations?patient_id=MRN-1")).toHaveLength(1);
  });
});

describe("HealthcareView answers that arrive out of order", () => {
  type Held = { method: string; url: string; answer: (body: unknown, status?: number) => Promise<void> };
  const second: HealthcarePatient = { ...PATIENT, id: "MRN-2", name: [{ family: "Sample", given: ["Ben"] }] };
  const enrolled: HealthcarePatient = { ...PATIENT, id: "MRN-9", name: [{ family: "Doe", given: ["Jane"] }] };
  const observation = (display: string) => ({ ...OBSERVATION, code: { coding: [{ code: "8867-4", display }] } });

  /** Loads the lists with failed appointments (so Retry shows), then holds every later request. */
  async function openWithHeldRequests() {
    const held: Held[] = [];
    let hold = false;
    stubHealthcare({ patients: [PATIENT, second] }, (url) =>
      !hold && url.endsWith("/healthcare/appointments") ? jsonResponse({ detail: "appointments down" }, 500) : undefined,
    );
    const answerNow = globalThis.fetch;
    stubFetch((url, init) => {
      if (!hold || url.endsWith("/auth/demo-session")) return answerNow(url, init);
      return new Promise<Response>((resolve) => {
        held.push({
          method: init?.method ?? "GET",
          url,
          answer: (body, status) =>
            act(async () => {
              resolve(jsonResponse(body, status));
              await new Promise((done) => setTimeout(done, 0));
            }),
        });
      });
    });
    render(<HealthcareView />);
    await screen.findByTestId("healthcare-load-error");
    await waitFor(() => expect(screen.queryByTestId("observations-loading")).not.toBeInTheDocument());
    hold = true;
    /** Waits for the nth held request with this method whose URL contains the text. */
    const request = (method: string, part: string, nth = 0) =>
      waitFor(() => at(held.filter((h) => h.method === method && h.url.includes(part)), nth));
    return { request };
  }

  it.each([
    ["the retry answers last", false],
    ["the retry answers first", true],
  ])("a patient enrolled during a Retry stays listed and chosen: %s", async (_name, retryFirst) => {
    const { request } = await openWithHeldRequests();

    fireEvent.click(screen.getByTestId("healthcare-load-error-retry"));
    const retry = await request("GET", "/patients");
    fireEvent.submit(screen.getByTestId("patient-intake-form"));
    await (await request("POST", "/patients")).answer(enrolled, 201);
    const newer = await request("GET", "/patients", 1);
    await (await request("GET", "/practitioners")).answer(PRACTITIONERS);
    await (await request("GET", "/appointments")).answer([APPOINTMENT]);
    if (retryFirst) await retry.answer([PATIENT, second]);
    await newer.answer([PATIENT, second, enrolled]);
    if (!retryFirst) await retry.answer([PATIENT, second]);

    expect(screen.getByTestId("select-enrolled-patient")).toHaveValue("MRN-9");
    expect(within(screen.getByTestId("select-enrolled-patient")).getAllByRole("option")).toHaveLength(3);
    // The other lists of the same Retry still arrive, and the loading state ends without an error.
    expect(screen.getByTestId("appointments-table")).toHaveTextContent("APPT-7");
    expect(screen.queryByTestId("healthcare-loading")).not.toBeInTheDocument();
    expect(screen.queryByTestId("healthcare-load-error")).not.toBeInTheDocument();
  });

  it("keeps the error of the newer patient list when the older Retry answers after it", async () => {
    const { request } = await openWithHeldRequests();

    fireEvent.click(screen.getByTestId("healthcare-load-error-retry"));
    const retry = await request("GET", "/patients");
    fireEvent.submit(screen.getByTestId("patient-intake-form"));
    await (await request("POST", "/patients")).answer(enrolled, 201);
    await (await request("GET", "/patients", 1)).answer({ detail: "patient list down" }, 503);
    await (await request("GET", "/practitioners")).answer(PRACTITIONERS);
    await (await request("GET", "/appointments")).answer([]);
    await retry.answer([PATIENT, second]);

    expect(screen.getByTestId("healthcare-load-error")).toHaveTextContent("Patients: patient list down");
    expect(screen.getByTestId("select-enrolled-patient")).toHaveValue("MRN-9");
  });

  it("an appointment booked during a Retry stays listed when the older list answers last", async () => {
    const { request } = await openWithHeldRequests();

    fireEvent.click(screen.getByTestId("healthcare-load-error-retry"));
    const retry = await request("GET", "/appointments");
    fireEvent.click(screen.getByTestId("submit-appointment-btn"));
    await (await request("POST", "/appointments")).answer(APPOINTMENT, 201);
    await (await request("GET", "/appointments", 1)).answer([APPOINTMENT]);
    await (await request("GET", "/patients")).answer([PATIENT, second]);
    await (await request("GET", "/practitioners")).answer(PRACTITIONERS);
    await retry.answer([]);

    expect(screen.getByTestId("appointments-table")).toHaveTextContent("APPT-7");
    expect(screen.queryByTestId("healthcare-loading")).not.toBeInTheDocument();
  });

  it("shows the observations of the patient picked while the list reloads after an enrolment", async () => {
    const { request } = await openWithHeldRequests();

    fireEvent.submit(screen.getByTestId("patient-intake-form"));
    await (await request("POST", "/patients")).answer(enrolled, 201);
    const list = await request("GET", "/patients");
    fireEvent.change(screen.getByTestId("select-enrolled-patient"), { target: { value: "MRN-2" } });
    await (await request("GET", "patient_id=MRN-2")).answer([observation("Reading of MRN-2")]);
    await list.answer([PATIENT, second, enrolled]);
    await (await request("GET", "patient_id=MRN-9")).answer([observation("Reading of MRN-9")]);

    expect(screen.getByTestId("select-enrolled-patient")).toHaveValue("MRN-2");
    expect(screen.getByTestId("observations-table")).toHaveTextContent("Reading of MRN-2");
  });

  it("shows the observations of the patient picked while an observation is being saved", async () => {
    const { request } = await openWithHeldRequests();

    fireEvent.submit(screen.getByTestId("observation-form"));
    const save = await request("POST", "/observations");
    fireEvent.change(screen.getByTestId("select-enrolled-patient"), { target: { value: "MRN-2" } });
    await (await request("GET", "patient_id=MRN-2")).answer([observation("Before")]);
    await save.answer(OBSERVATION, 201);
    await (await request("GET", "patient_id=MRN-2", 1)).answer([observation("Reading of MRN-2")]);

    expect(screen.getByTestId("observations-table")).toHaveTextContent("Reading of MRN-2");
  });
});

describe("HealthcareView read-only demo mode", () => {
  it("disables every form that saves data and keeps the dosage calculator usable", async () => {
    const fetchMock = stubHealthcare({}, writableHealth);

    render(<HealthcareView readOnlyDemo />);

    await screen.findByTestId("active-patient-card");
    for (const testId of ["submit-patient-btn", "submit-observation-btn", "submit-appointment-btn"]) {
      const button = screen.getByTestId(testId);
      expect(button).toBeDisabled();
      expect(button).toHaveAttribute("title", READ_ONLY_DEMO_TITLE);
    }
    expect(screen.getByTestId("submit-dosage-btn")).toBeEnabled();
    // Pressing Enter in a disabled form's field must not save anything either.
    fireEvent.submit(screen.getByTestId("patient-intake-form"));
    expect(callsTo(fetchMock, "POST", "/healthcare/patients")).toHaveLength(0);
  });
});

describe("HealthcareView defect hooks", () => {
  // Each form offers only the defects its route really fires (backend
  // routers/healthcare.py resolve_defect: one registry defect per header).
  const optionValues = (testId: string) =>
    within(screen.getByTestId(testId))
      .getAllByRole("option")
      .map((option) => (option as HTMLOptionElement).value);

  it("offers each form only the defects that fire on its route", async () => {
    stubHealthcare();

    render(<HealthcareView />);
    await waitFor(() => expect(screen.queryByTestId("healthcare-loading")).not.toBeInTheDocument());

    expect(optionValues("select-patient-defect")).toEqual([
      "",
      "DEF-HC-001",
      "PHI_EXPOSURE_UNMASKED_SSN",
      "DEF-HC-002",
      "FHIR_SCHEMA_VALIDATION_FAILURE",
    ]);
    expect(optionValues("select-appt-defect")).toEqual(["", "DEF-HC-003", "CONCURRENT_APPOINTMENT_DOUBLE_BOOKING"]);
    expect(optionValues("select-dosage-defect")).toEqual(["", "DEF-HC-004", "CLINICAL_DOSAGE_ROUNDING_ERROR"]);
    expect(screen.getByRole("option", { name: "FHIR_SCHEMA_VALIDATION_FAILURE (DEF-HC-002)" })).toBeInTheDocument();
  });
});

describe("HealthcareView main actions", () => {
  it("enrols a patient with the defect header and shows the masked record", async () => {
    const created: HealthcarePatient = { ...PATIENT, id: "MRN-2", name: [{ family: "Tester", given: ["Kim"] }] };
    const fetchMock = stubHealthcare({ patients: [] }, (url, init) =>
      init?.method === "POST" && url.endsWith("/healthcare/patients") ? jsonResponse(created, 201) : undefined,
    );
    const user = userEvent.setup();

    render(<HealthcareView />);
    await waitFor(() => expect(screen.queryByTestId("healthcare-loading")).not.toBeInTheDocument());

    await user.clear(screen.getByTestId("input-patient-firstname"));
    await user.type(screen.getByTestId("input-patient-firstname"), "Kim");
    await user.clear(screen.getByTestId("input-patient-lastname"));
    await user.type(screen.getByTestId("input-patient-lastname"), "Tester");
    await user.selectOptions(
      screen.getByTestId("select-patient-defect"),
      within(screen.getByTestId("select-patient-defect")).getAllByRole("option")[1]!,
    );
    await user.click(screen.getByTestId("submit-patient-btn"));

    expect(await screen.findByTestId("healthcare-success-banner")).toHaveTextContent(
      "Patient Kim Tester enrolled successfully (MRN: MRN-2)",
    );
    const [[, init]] = callsTo(fetchMock, "POST", "/healthcare/patients") as [[string, RequestInit]];
    expect(requestJsonBody(init)).toMatchObject({
      resourceType: "Patient",
      name: [{ family: "Tester", given: ["Kim"] }],
    });
    expect(requestHeader(init, "X-Simulate-Defect")).toBeTruthy();
    expect(screen.getByTestId("patient-name")).toHaveTextContent("Kim Tester");
  });

  it("shows the API error when enrolment fails", async () => {
    stubHealthcare({}, (url, init) =>
      init?.method === "POST" && url.endsWith("/healthcare/patients")
        ? jsonResponse({ detail: "SSN format rejected" }, 422)
        : undefined,
    );
    const user = userEvent.setup();

    render(<HealthcareView />);
    await screen.findByTestId("active-patient-card");
    await user.click(screen.getByTestId("submit-patient-btn"));

    expect(await screen.findByTestId("healthcare-error-banner")).toHaveTextContent("SSN format rejected");
    expect(screen.queryByTestId("healthcare-success-banner")).not.toBeInTheDocument();
  });

  it("records an observation for the active patient from a LOINC preset", async () => {
    const fetchMock = stubHealthcare({}, (url, init) =>
      init?.method === "POST" && url.endsWith("/healthcare/observations") ? jsonResponse(OBSERVATION, 201) : undefined,
    );
    const user = userEvent.setup();

    render(<HealthcareView />);
    await screen.findByTestId("active-patient-card");

    await user.selectOptions(screen.getByTestId("select-loinc-preset"), "2339-0");
    expect(screen.getByTestId("input-obs-display")).toHaveValue("Blood glucose");
    expect(screen.getByTestId("input-obs-unit")).toHaveValue("mg/dL");
    await user.click(screen.getByTestId("submit-observation-btn"));

    expect(await screen.findByTestId("healthcare-success-banner")).toHaveTextContent(
      "Clinical observation recorded for Patient MRN-1 (Blood glucose: 95 mg/dL)",
    );
    const [[, init]] = callsTo(fetchMock, "POST", "/healthcare/observations") as [[string, RequestInit]];
    expect(requestJsonBody(init)).toMatchObject({
      subject: { reference: "Patient/MRN-1" },
      code: { coding: [{ code: "2339-0", display: "Blood glucose" }] },
      valueQuantity: { value: 95, unit: "mg/dL" },
    });
  });

  it("schedules an appointment with the chosen practitioner", async () => {
    const fetchMock = stubHealthcare({}, (url, init) =>
      init?.method === "POST" && url.endsWith("/healthcare/appointments") ? jsonResponse(APPOINTMENT, 201) : undefined,
    );
    const user = userEvent.setup();

    render(<HealthcareView />);
    await screen.findByTestId("active-patient-card");

    await user.selectOptions(screen.getByTestId("select-practitioner"), "Practitioner/DR-ROSS-02");
    await user.click(screen.getByTestId("submit-appointment-btn"));

    expect(await screen.findByTestId("healthcare-success-banner")).toHaveTextContent(
      "Appointment APPT-7 scheduled with Practitioner/DR-ROSS-02.",
    );
    const [[, init]] = callsTo(fetchMock, "POST", "/healthcare/appointments") as [[string, RequestInit]];
    expect(requestJsonBody(init)).toMatchObject({
      participant: [
        { actor: { reference: "Patient/MRN-1" } },
        { actor: { reference: "Practitioner/DR-ROSS-02" } },
      ],
    });
    expect(requestHeader(init, "X-Simulate-Defect")).toBeNull();
  });

  it("calculates a dosage and shows the result and any warning", async () => {
    const fetchMock = stubHealthcare({}, (url, init) =>
      init?.method === "POST" && url.endsWith("/healthcare/dosage/calculate")
        ? jsonResponse({
            patient_id: "MRN-1",
            drug_name: "Amoxicillin",
            patient_weight_kg: 15.7,
            recommended_mg_per_kg: 20,
            single_dose_mg: 310,
            daily_total_mg: 930,
            frequency_hours: 8,
            precision_verified: false,
            warning: "Dose truncated",
          })
        : undefined,
    );
    const user = userEvent.setup();

    render(<HealthcareView />);
    await screen.findByTestId("active-patient-card");
    await user.click(screen.getByTestId("submit-dosage-btn"));

    expect(await screen.findByTestId("dosage-single-dose")).toHaveTextContent("310 mg");
    expect(screen.getByTestId("dosage-daily-total")).toHaveTextContent("930 mg/day");
    expect(screen.getByTestId("dosage-precision-badge")).toHaveTextContent("ROUNDING ERROR DETECTED");
    expect(screen.getByTestId("dosage-warning-alert")).toHaveTextContent("Dose truncated");
    const [[, init]] = callsTo(fetchMock, "POST", "/healthcare/dosage/calculate") as [[string, RequestInit]];
    expect(requestJsonBody(init)).toEqual({
      patient_id: "MRN-1",
      drug_name: "Amoxicillin",
      patient_weight_kg: 15.7,
      recommended_mg_per_kg: 20,
      frequency_hours: 8,
    });
  });

  it("rejects a dosage with a non-numeric weight without calling the API", async () => {
    const fetchMock = stubHealthcare();

    render(<HealthcareView />);
    await screen.findByTestId("active-patient-card");
    // A type="number" input would drop letters, so set the value directly.
    fireEvent.change(screen.getByTestId("input-dosage-weight"), { target: { value: "" } });
    fireEvent.submit(screen.getByTestId("dosage-form"));

    expect(await screen.findByTestId("healthcare-error-banner")).toHaveTextContent(
      "Weight, mg/kg, and frequency must be valid numbers",
    );
    expect(callsTo(fetchMock, "POST", "/healthcare/dosage/calculate")).toHaveLength(0);
  });

  it("asks for a patient before recording an observation when none is enrolled", async () => {
    const fetchMock = stubHealthcare({ patients: [] });

    render(<HealthcareView />);
    await waitFor(() => expect(screen.queryByTestId("healthcare-loading")).not.toBeInTheDocument());

    expect(screen.getByTestId("submit-observation-btn")).toBeDisabled();
    fireEvent.submit(screen.getByTestId("observation-form"));

    expect(await screen.findByTestId("healthcare-error-banner")).toHaveTextContent(
      "Please select or register a patient first.",
    );
    expect(callsTo(fetchMock, "POST", "/healthcare/observations")).toHaveLength(0);
  });

  it("resets the workflow messages and form", async () => {
    stubHealthcare({}, (_url, init) =>
      init?.method === "POST" ? jsonResponse({ detail: "nope" }, 400) : undefined,
    );
    const user = userEvent.setup();

    render(<HealthcareView />);
    await screen.findByTestId("active-patient-card");
    await user.clear(screen.getByTestId("input-patient-firstname"));
    await user.type(screen.getByTestId("input-patient-firstname"), "Changed");
    await user.click(screen.getByTestId("submit-patient-btn"));
    await screen.findByTestId("healthcare-error-banner");

    await user.click(screen.getByTestId("healthcare-reset-btn"));

    expect(screen.queryByTestId("healthcare-error-banner")).not.toBeInTheDocument();
    expect(screen.getByTestId("input-patient-firstname")).toHaveValue("Jane");
  });
});

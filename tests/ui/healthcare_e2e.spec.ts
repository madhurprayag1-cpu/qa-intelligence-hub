import { expect, test } from "@playwright/test";
import { HealthcarePage } from "./pages/HealthcarePage";

/**
 * Healthcare E2E Test Suite – Phase 1B.4
 *
 * Tests the complete FHIR clinical workflow through the real browser:
 *   - Domain selection from the persistent Domain Selector
 *   - Patient Intake with SSN and phone masking
 *   - LOINC vital/lab observation recording and table rendering
 *   - Practitioner appointment scheduling (happy + double-booking prevention)
 *   - Pediatric dosage calculation (happy + defect simulation)
 *   - Validation / error scenarios
 *
 * Rules (AGENTS.md §16):
 *   - Uses real frontend → backend API → PostgreSQL persistence flow.
 *   - No domain APIs are mocked. HC-10 only empties the patient list, because
 *     other tests enroll patients in the same database.
 *   - Relies only on stable data-testid / ARIA selectors.
 *   - No arbitrary sleeps; uses deterministic Playwright waits.
 */
/** A 45-minute slot no other test or earlier run uses: a random minute in 2030-2039. */
function uniqueSlot(): { startDateTime: string; endDateTime: string } {
  const iso = (ms: number) => new Date(ms).toISOString().replace(".000Z", "Z");
  const minutes = Math.floor(Math.random() * 10 * 365 * 24 * 60);
  const start = Date.UTC(2030, 0, 1) + minutes * 60_000;
  return { startDateTime: iso(start), endDateTime: iso(start + 45 * 60_000) };
}

test.describe("Healthcare FHIR Workflow E2E Suite", () => {
  // -------------------------------------------------------------------
  // 1. Domain Selection
  // -------------------------------------------------------------------
  test("HC-01: Domain selector switches to Healthcare view", async ({ page }) => {
    const hcPage = new HealthcarePage(page);
    await hcPage.goto();

    // Domain selector bar must be visible
    await expect(hcPage.byTestId("domain-selector")).toBeVisible();
    // Domain button shows active state
    const domainBtn = hcPage.byTestId("domain-select-healthcare");
    await expect(domainBtn).toHaveAttribute("aria-selected", "true");

    // Healthcare view root is visible
    await expect(hcPage.view).toBeVisible();
    await expect(hcPage.banner).toBeVisible();
    await expect(hcPage.banner).toContainText(/Healthcare|FHIR/i);

    // Patient intake form is rendered
    await expect(hcPage.patientIntakeCard).toBeVisible();
    await expect(hcPage.submitPatientBtn).toBeVisible();
  });

  // -------------------------------------------------------------------
  // 2. Patient Intake & Masking
  // -------------------------------------------------------------------
  test("HC-02: Patient intake enrolls patient and masks the SSN and phone", async ({ page }) => {
    const hcPage = new HealthcarePage(page);
    await hcPage.goto();

    const ts = Date.now();
    const msg = await hcPage.enrollPatient({
      firstName: "Emma",
      lastName: `E2E${ts}`,
      dob: "1990-03-22",
      gender: "female",
      phone: "+1-555-202-9901",
      ssn: "987-65-4321",
      email: `emma.e2e${ts}@synthetic.qahub.io`,
    });

    expect(msg).toContain("enrolled successfully");
    expect(msg).toContain("SSN and phone masked");

    // Active patient card should now be visible
    await expect(hcPage.activePatientCard).toBeVisible();

    // The badge says what was checked, not a compliance claim
    await expect(hcPage.hipaaStatusBadge).toContainText("SSN MASKED");

    // SSN must be masked – should NOT contain the raw digits
    const ssnText = await hcPage.patientSsnMasked.textContent() ?? "";
    expect(ssnText).toContain("***");
    expect(ssnText).not.toContain("987-65-4321");

    // Phone must be masked
    const phoneText = await hcPage.patientPhoneMasked.textContent() ?? "";
    expect(phoneText).toContain("***");
  });

  // -------------------------------------------------------------------
  // 3. Vital Observation Recording
  // -------------------------------------------------------------------
  test("HC-03: Record LOINC heart-rate observation and see it in the table", async ({ page }) => {
    const hcPage = new HealthcarePage(page);
    await hcPage.goto();

    // Enroll a patient first
    const ts = Date.now();
    await hcPage.enrollPatient({
      firstName: "Obs",
      lastName: `Patient${ts}`,
      phone: "+1-555-303-1111",
      ssn: "111-22-3333",
      email: `obs.patient${ts}@synthetic.qahub.io`,
    });

    // Record a heart-rate observation using LOINC preset 8867-4
    await hcPage.recordObservation({ loincPreset: "8867-4", value: "78" });

    // The observations table wrapper must be present
    await expect(hcPage.observationsTableWrapper).toBeVisible();
    await expect(hcPage.observationsTable).toBeVisible();

    // Table should contain the observation display name
    await expect(hcPage.observationsTable).toContainText(/Heart rate/i);
    // And the value we submitted
    await expect(hcPage.observationsTable).toContainText("78");
  });

  // -------------------------------------------------------------------
  // 4. Blood Glucose Observation
  // -------------------------------------------------------------------
  test("HC-04: Record blood-glucose LOINC observation", async ({ page }) => {
    const hcPage = new HealthcarePage(page);
    await hcPage.goto();

    const ts = Date.now();
    await hcPage.enrollPatient({
      firstName: "Glucose",
      lastName: `Patient${ts}`,
      phone: "+1-555-304-2222",
      ssn: "222-33-4444",
      email: `glucose.patient${ts}@synthetic.qahub.io`,
    });

    await hcPage.recordObservation({ loincPreset: "2339-0", value: "105" });
    await expect(hcPage.observationsTable).toBeVisible();
    await expect(hcPage.observationsTable).toContainText(/Blood glucose/i);
    await expect(hcPage.observationsTable).toContainText("105");
  });

  // -------------------------------------------------------------------
  // 5. Appointment Scheduling – Happy Path
  // -------------------------------------------------------------------
  test("HC-05: Schedule practitioner appointment – happy path", async ({ page }) => {
    const hcPage = new HealthcarePage(page);
    await hcPage.goto();

    const ts = Date.now();
    await hcPage.enrollPatient({
      firstName: "Appt",
      lastName: `Patient${ts}`,
      phone: "+1-555-305-3333",
      ssn: "333-44-5555",
      email: `appt.patient${ts}@synthetic.qahub.io`,
    });

    await hcPage.scheduleAppointment(uniqueSlot());

    await expect(hcPage.successBanner).toContainText(/Appointment \S+ scheduled with Practitioner\//);
    await expect(hcPage.appointmentsTable).toBeVisible();
  });

  // -------------------------------------------------------------------
  // 6. Appointment – Double-Booking Defect Simulation
  // -------------------------------------------------------------------
  test("HC-06: a taken slot is refused, and DEF-HC-003 books it twice", async ({ page }) => {
    const hcPage = new HealthcarePage(page);
    await hcPage.goto();

    const ts = Date.now();
    await hcPage.enrollPatient({
      firstName: "DblBook",
      lastName: `Patient${ts}`,
      phone: "+1-555-306-4444",
      ssn: "444-55-6666",
      email: `dblbook.patient${ts}@synthetic.qahub.io`,
    });

    // Book the slot once, and prove a second booking of it is refused.
    const slot = uniqueSlot();
    await hcPage.scheduleAppointment(slot);
    await expect(hcPage.successBanner).toContainText(/Appointment \S+ scheduled/);
    await hcPage.scheduleAppointment(slot);
    await expect(hcPage.errorBanner).toContainText("Practitioner calendar conflict");

    // The defect skips that check: the same slot is now booked a second time.
    await hcPage.scheduleAppointment({ ...slot, defect: "DEF-HC-003" });
    await expect(hcPage.successBanner).toContainText("double booking");
    await expect(hcPage.errorBanner).toHaveCount(0);
  });

  // -------------------------------------------------------------------
  // 7. Pediatric Dosage Calculator – Happy Path
  // -------------------------------------------------------------------
  test("HC-07: Pediatric dosage calculator produces structured result", async ({ page }) => {
    const hcPage = new HealthcarePage(page);
    await hcPage.goto();

    await hcPage.calculateDosage({
      drug: "Amoxicillin",
      weightKg: "15.5",
      mgPerKg: "20",
      frequencyHours: "8",
    });

    // Result box should appear with dosage details
    await expect(hcPage.dosageResultBox).toBeVisible({ timeout: 12000 });

    // Should contain drug name and numeric dose result
    await expect(hcPage.dosageResultBox).toContainText(/Amoxicillin/i);
    await expect(hcPage.dosageResultBox).toContainText(/mg/i);
  });

  // -------------------------------------------------------------------
  // 8. Dosage – DEF-HC-004 Rounding Defect Simulation
  // -------------------------------------------------------------------
  test("HC-08: DEF-HC-004 rounds the default dose down and the result reports it", async ({ page }) => {
    const hcPage = new HealthcarePage(page);
    await hcPage.goto();

    // Default form values: 15.7 kg x 20 mg/kg = 314 mg.
    await hcPage.calculateDosage({});
    await expect(page.getByTestId("dosage-single-dose")).toHaveText("314 mg");
    await expect(page.getByTestId("dosage-precision-badge")).toContainText("PRECISION VERIFIED");

    // The defect rounds down to the nearest 10 mg.
    await hcPage.calculateDosage({ defect: "DEF-HC-004" });
    await expect(page.getByTestId("dosage-single-dose")).toHaveText("310 mg");
    await expect(page.getByTestId("dosage-precision-badge")).toContainText("ROUNDING ERROR DETECTED");
    await expect(page.getByTestId("dosage-warning-alert")).toBeVisible();
  });

  // -------------------------------------------------------------------
  // 9. Patient Intake – DEF-HC-001 HIPAA PII Leak Defect
  // -------------------------------------------------------------------
  test("HC-09: DEF-HC-001 HIPAA PII leak defect exposes raw SSN in response", async ({ page }) => {
    const hcPage = new HealthcarePage(page);
    await hcPage.goto();

    const ts = Date.now();
    // Select the HIPAA leak defect before enrolling
    await hcPage.selectPatientDefect.selectOption("DEF-HC-001");

    await hcPage.inputFirstName.fill("Leaking");
    await hcPage.inputLastName.fill(`Patient${ts}`);
    await hcPage.inputPhone.fill("+1-555-900-0001");
    await hcPage.inputSsn.fill("999-88-7777");
    await hcPage.inputEmail.fill(`leak.patient${ts}@synthetic.qahub.io`);
    await hcPage.submitPatientBtn.click();

    // After enrollment, the SSN field should contain unmasked data (defect behavior)
    await expect(hcPage.activePatientCard).toBeVisible({ timeout: 12000 });
    // DEF-HC-001: the full SSN comes back, and the badge says so
    await expect(hcPage.patientSsnMasked).toHaveText("999-88-7777");
    await expect(hcPage.hipaaStatusBadge).toContainText("PHI LEAK DETECTED");
  });

  // -------------------------------------------------------------------
  // 10. Validation – Submit observation without active patient
  // -------------------------------------------------------------------
  test("HC-10: Without an active patient, observations and appointments cannot be submitted", async ({ page }) => {
    await page.route("**/healthcare/patients", (route) =>
      route.fulfill({ status: 200, headers: { "access-control-allow-origin": "*" }, contentType: "application/json", body: "[]" }),
    );
    const patientsLoaded = page.waitForResponse((r) => r.url().endsWith("/healthcare/patients") && r.request().method() === "GET");
    const hcPage = new HealthcarePage(page);
    await hcPage.goto();
    await patientsLoaded;

    await expect(hcPage.selectPractitioner.locator("option").first()).toBeAttached();
    await expect(hcPage.activePatientCard).toHaveCount(0);
    await expect(hcPage.submitObservationBtn).toBeDisabled();
    await expect(hcPage.submitAppointmentBtn).toBeDisabled();
    // The intake form is the way forward, so it stays open.
    await expect(hcPage.submitPatientBtn).toBeEnabled();
  });
});

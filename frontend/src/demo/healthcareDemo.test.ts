import { beforeEach, expect, it } from "vitest";
import { clearDemo } from "./demoStore";
import {
  demoCreatePatient,
  demoListAppointments,
  demoListObservations,
  demoListPatients,
  demoRecordObservation,
  demoScheduleAppointment,
} from "./healthcareDemo";
import scenarios from "./healthcareScenarios.json";

type Obs = Record<string, unknown>;
type Step = Record<string, string | number>;
type Scenario = { name: string; steps: Step[]; expect: Obs[] };

const fail = (op: string, err: unknown): Obs => ({ op, code: (err as { status?: number }).status ?? 0 });

/** Runs the scenario on the demo and records what the real-API test records. */
function observe(sc: Scenario): Obs[] {
  const year = 2200 + Math.floor(Math.random() * 700);
  const date = `${year}-${String(1 + Math.floor(Math.random() * 12)).padStart(2, "0")}-${String(1 + Math.floor(Math.random() * 28)).padStart(2, "0")}`;
  let patient = "";
  let appt = "";
  return sc.steps.map((step) => {
    const op = String(step.op);
    try {
      if (op === "patient") {
        const p = demoCreatePatient({
          resourceType: "Patient",
          name: [{ family: step.family, given: [step.given] }],
          gender: step.gender,
          birthDate: step.dob,
          telecom: [{ system: "phone", value: step.phone }],
          ssn_raw: step.ssn,
        });
        patient = p.id;
        return { op, code: 201, id_prefix: p.id.startsWith("MRN-HC-"), ssn_masked: p.ssn_masked, phone_masked: p.phone_masked, telecom_phone: p.telecom![0]!.value };
      }
      if (op === "listp") {
        const mine = demoListPatients().find((p) => p.id === patient)!;
        return { op, found: true, last_name: mine.last_name, phone: mine.phone };
      }
      if (op === "obs") {
        const o = demoRecordObservation({
          resourceType: "Observation",
          status: "final",
          subject: { reference: `Patient/${patient}` },
          code: { coding: [{ code: step.code, display: step.display, system: "http://loinc.org" }] },
          effectiveDateTime: "2030-01-01T00:00:00Z",
          valueQuantity: { value: step.value, unit: step.unit },
        });
        return { op, code: 201, status: o.status, subject_ok: o.subject?.reference === `Patient/${patient}` };
      }
      if (op === "listo") {
        return { op, codes: demoListObservations(patient).map((o) => o.code.coding[0]!.code).sort() };
      }
      if (op === "appt") {
        const a = demoScheduleAppointment({
          resourceType: "Appointment",
          status: "booked",
          start: String(step.start).replace("{DATE}", date),
          end: String(step.end).replace("{DATE}", date),
          participant: [
            { actor: { reference: `Patient/${patient}` }, status: "accepted" },
            { actor: { reference: String(step.practitioner ?? "Practitioner/DR-CHEN-01") }, status: "accepted" },
          ],
        });
        appt = a.id!;
        return { op, code: 201, status: a.status };
      }
      if (op === "lista") return { op, found: demoListAppointments().some((a) => a.id === appt) };
      throw new Error(op);
    } catch (err) {
      return fail(op, err);
    }
  });
}

beforeEach(() => clearDemo("healthcare"));

for (const sc of scenarios.scenarios as unknown as Scenario[]) {
  it(`demo gives the real API's answers: ${sc.name}`, () => {
    expect(observe(sc)).toEqual(sc.expect);
  });
}

it("another tab-mate's observations never show for a different patient", () => {
  const a = demoCreatePatient({ name: [{ family: "A", given: ["A"] }], gender: "male", birthDate: "2000-01-01" });
  const b = demoCreatePatient({ name: [{ family: "B", given: ["B"] }], gender: "male", birthDate: "2000-01-01" });
  demoRecordObservation({ subject: { reference: `Patient/${a.id}` }, code: { coding: [{ code: "1", system: "x" }] }, effectiveDateTime: "2030-01-01T00:00:00Z" });
  expect(demoListObservations(a.id)).toHaveLength(1);
  expect(demoListObservations(b.id)).toHaveLength(0);
});

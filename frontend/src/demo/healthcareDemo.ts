import { ApiError } from "../api";
import type { HealthcareAppointment, HealthcareObservation, HealthcarePatient } from "../types";
import { loadDemo, saveDemo } from "./demoStore";

/**
 * Browser-only healthcare demo for the read-only public site: the main journey
 * (enrol a patient, record an observation, book an appointment, see the lists)
 * on a tab-only copy. Rules mirror backend/app/routers/healthcare.py;
 * tests/api/test_demo_healthcare_parity.py compares them with the real API.
 * Only synthetic values are used; the SSN is masked before it is stored.
 */

const KEY = "healthcare";

interface Store {
  patients: HealthcarePatient[];
  observations: HealthcareObservation[];
  appointments: HealthcareAppointment[];
}
const empty = (): Store => ({ patients: [], observations: [], appointments: [] });
const read = () => loadDemo<Store>(KEY, empty);
const write = (s: Store) => saveDemo(KEY, s);

const bad = (message: string, status = 422) => new ApiError("http", message, { status, detail: message });
const token = () => Array.from(crypto.getRandomValues(new Uint8Array(6)), (b) => b.toString(16).padStart(2, "0")).join("").toUpperCase();

const GENDERS = ["male", "female", "other", "unknown"];

/** Keeps the last four digits, like HIPAAMasker in domains/healthcare/models.py. */
function maskLast4(value: string | undefined, shape: (last4: string) => string): string | undefined {
  if (!value) return undefined;
  const digits = value.replace(/\D/g, "");
  if (digits.length < 4) return shape("****");
  return shape(digits.slice(-4));
}
export const maskSsn = (v?: string) => maskLast4(v, (l) => `***-**-${l}`);
export const maskPhone = (v?: string) => maskLast4(v, (l) => `***-***-${l}`);

type Raw = Record<string, unknown>;

export function demoCreatePatient(body: Raw): HealthcarePatient {
  const names = Array.isArray(body.name) ? (body.name as Array<{ family?: string; given?: string[] }>) : [];
  const family = names[0]?.family;
  if (!family || !family.trim()) throw bad("FHIR R4 Patient Contract Validation Failure: name.0.family: String should have at least 1 character");
  const gender = typeof body.gender === "string" ? body.gender : "";
  if (!GENDERS.includes(gender)) throw bad("FHIR R4 Patient Contract Validation Failure: gender: Input should be 'male', 'female', 'other' or 'unknown'");
  const birthDate = typeof body.birthDate === "string" ? body.birthDate : "";
  if (!/^\d{4}-\d{2}-\d{2}$/.test(birthDate)) throw bad("FHIR R4 Patient Contract Validation Failure: birthDate: String should match pattern '^\\d{4}-\\d{2}-\\d{2}$'");
  const telecom = Array.isArray(body.telecom) ? (body.telecom as Array<{ system: string; value: string }>) : [];
  const phone = telecom.find((t) => t.system === "phone")?.value;
  const phoneMasked = maskPhone(phone);
  const id = `MRN-HC-${token()}`;
  const patient: HealthcarePatient = {
    resourceType: "Patient",
    id,
    name: [{ family, given: names[0]?.given ?? [] }],
    telecom: telecom.map((t) => (t.system === "phone" && phoneMasked ? { ...t, value: phoneMasked } : t)),
    gender,
    birthDate,
    ssn_masked: maskSsn(typeof body.ssn_raw === "string" ? body.ssn_raw : undefined),
    ...(phoneMasked ? { phone_masked: phoneMasked } : {}),
  };
  const s = read();
  s.patients.push({
    ...patient,
    mrn: id,
    first_name: patient.name?.[0]?.given[0] ?? "",
    last_name: family,
    status: "active",
    dob: birthDate,
    phone: phoneMasked ?? null,
  } as HealthcarePatient);
  write(s);
  return patient;
}

export function demoListPatients(): HealthcarePatient[] {
  return read().patients;
}

export function demoRecordObservation(body: Raw): HealthcareObservation {
  const code = body.code as { coding?: unknown[] } | undefined;
  if (!code?.coding || code.coding.length === 0) throw bad("FHIR R4 Observation Contract Validation Failure: code.coding: List should have at least 1 item");
  const subject = body.subject as { reference?: string } | undefined;
  if (!subject?.reference) throw bad("FHIR R4 Observation Contract Validation Failure: subject: Field required");
  if (typeof body.effectiveDateTime !== "string") throw bad("FHIR R4 Observation Contract Validation Failure: effectiveDateTime: Field required");
  const record = {
    resourceType: "Observation",
    id: `OBS-${token()}`,
    status: (body.status as string) ?? "final",
    code: code as HealthcareObservation["code"],
    subject: { reference: subject.reference },
    effectiveDateTime: body.effectiveDateTime,
    ...(body.valueQuantity ? { valueQuantity: body.valueQuantity as HealthcareObservation["valueQuantity"] } : {}),
  } as HealthcareObservation;
  const s = read();
  s.observations.push(record);
  write(s);
  return record;
}

export function demoListObservations(patientId?: string): HealthcareObservation[] {
  const all = read().observations;
  return patientId ? all.filter((o) => o.subject?.reference === `Patient/${patientId}`) : all;
}

/** A time without an offset is read as UTC, like parse_utc_instant on the server. */
function instant(value: unknown): number | null {
  if (typeof value !== "string" || !value.trim()) return null;
  const text = value.trim();
  const withZone = /(Z|[+-]\d{2}:?\d{2})$/i.test(text) ? text : `${text}Z`;
  const t = Date.parse(withZone);
  if (Number.isNaN(t)) return null;
  // Date.parse rolls an impossible day (2030-02-30) over to the next month; the server refuses it.
  const day = /^(\d{4})-(\d{2})-(\d{2})/.exec(text);
  if (day) {
    const [, y, m, d] = day;
    const check = new Date(Date.UTC(Number(y), Number(m) - 1, Number(d)));
    if (check.getUTCMonth() !== Number(m) - 1 || check.getUTCDate() !== Number(d)) return null;
  }
  return t;
}

export function demoScheduleAppointment(body: Raw): HealthcareAppointment {
  const start = instant(body.start);
  const end = instant(body.end);
  const participants = Array.isArray(body.participant) ? (body.participant as HealthcareAppointment["participant"]) : [];
  if (participants.length === 0) throw bad("FHIR R4 Appointment Contract Validation Failure: participant: List should have at least 1 item");
  if (start === null) throw bad("FHIR R4 Appointment Contract Validation Failure: start is not a valid ISO 8601 date/time");
  if (end === null) throw bad("FHIR R4 Appointment Contract Validation Failure: end is not a valid ISO 8601 date/time");
  if (end < start) throw bad("FHIR R4 Appointment Contract Validation Failure: end must not be before start");
  const practitioner = participants.map((p) => p.actor.reference).find((r) => r.startsWith("Practitioner/")) ?? "Practitioner/DR-CHEN-01";
  const s = read();
  const clash = end > start
    ? s.appointments.find((a) => {
        const aStart = instant(a.start)!;
        const aEnd = instant(a.end)!;
        return a.status === "booked" && a.participant.some((p) => p.actor.reference === practitioner) && aStart < end && aEnd > start;
      })
    : undefined;
  if (clash) {
    throw bad(`Practitioner calendar conflict: Practitioner '${practitioner}' is already booked between ${clash.start} and ${clash.end}.`, 409);
  }
  const record: HealthcareAppointment = {
    resourceType: "Appointment",
    id: `APPT-HC-${token()}`,
    status: "booked",
    start: String(body.start),
    end: String(body.end),
    participant: participants,
  };
  s.appointments.push(record);
  write(s);
  return record;
}

export function demoListAppointments(): HealthcareAppointment[] {
  return read().appointments;
}

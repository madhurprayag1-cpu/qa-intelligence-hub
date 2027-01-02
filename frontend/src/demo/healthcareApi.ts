import {
  createHealthcarePatient,
  fetchHealthcareAppointments,
  fetchHealthcareObservations,
  fetchHealthcarePatients,
  recordHealthcareObservation,
  scheduleHealthcareAppointment,
} from "../api";
import {
  demoCreatePatient,
  demoListAppointments,
  demoListObservations,
  demoListPatients,
  demoRecordObservation,
  demoScheduleAppointment,
} from "./healthcareDemo";

/** The healthcare saving and record calls the view makes: the real API on a normal site. */
export const REAL_HEALTHCARE_API = {
  createHealthcarePatient,
  fetchHealthcarePatients,
  recordHealthcareObservation,
  fetchHealthcareObservations,
  scheduleHealthcareAppointment,
  fetchHealthcareAppointments,
};

// The demo answers have the same fields as the server's; optional ones are typed loosely on the client.
const later = <T>(run: () => unknown) => Promise.resolve().then(run) as Promise<T>;

/** The same calls answered from the tab-only demo copy, for the read-only public site. Defect switches are ignored. */
export const DEMO_HEALTHCARE_API: typeof REAL_HEALTHCARE_API = {
  createHealthcarePatient: (b) => later(() => demoCreatePatient(b)),
  fetchHealthcarePatients: () => later(() => demoListPatients()),
  recordHealthcareObservation: (b) => later(() => demoRecordObservation(b)),
  fetchHealthcareObservations: (id) => later(() => demoListObservations(id)),
  scheduleHealthcareAppointment: (b) => later(() => demoScheduleAppointment(b)),
  fetchHealthcareAppointments: () => later(() => demoListAppointments()),
};

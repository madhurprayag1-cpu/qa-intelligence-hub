import type { HealthcareAppointment } from "../types";

export function HealthcareAppointmentsView({ appointments }: { appointments: HealthcareAppointment[] }) {
  return (
    <div className="mt-4" data-testid="appointments-list-wrapper">
      <h4>Scheduled Visits ({appointments.length})</h4>
      <div className="table-responsive mt-2">
        <table className="data-table" data-testid="appointments-table">
          <thead>
            <tr>
              <th>Appt ID</th>
              <th>Practitioner</th>
              <th>Start Time</th>
              <th>Status</th>
            </tr>
          </thead>
          <tbody>
            {appointments.map((a, idx) => (
              <tr key={a.id || `appt-${idx}`}>
                <td><code>{a.id}</code></td>
                <td>
                  {a.participant?.find((p) => p.actor.reference.includes("Practitioner"))?.actor.reference.replace("Practitioner/", "") || "Clinician"}
                </td>
                <td>{a.start ? new Date(a.start).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : "N/A"}</td>
                <td><span className="status-badge badge-active">{a.status}</span></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

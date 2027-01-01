# Synthetic airline payment reference (inactive; review only)

Four fixed existing cases under REQ-PAY-001. Prior reviewed contract:
`89d22bf491f51a2b15e92af2b82f955d87295c4f`, requirement registry blob
`bd4936f57b9eaeeb0adfd8a5f05a828f0a223f04`, business pilot A in
`docs/AUTONOMOUS_DELIVERY.md` blob `9733b05dcb01a250cd5b160fdb9a9151bc83fbbe`,
original test blob `98dfffa6e1461e09a64e27f31f190b307d37d82a`. Independent
literal one-seat fixture 24999 EUR cents, no ancillary; no expected values
from application response. Capture blob `448167fbc7297dc554ec5fb7956b2bc60fc7029c`.

Actual local synthetic SQLite JUnit properties contain bounded primitive
observations only: statuses, integer cents/counts, identity relationships as
booleans, ACK completion and retry stages. No credentials, keys, identifiers,
passenger names, email, response bodies, or real provider calls. The fourth
case is an expected negative control: 32549-cent drift must be rejected by the
original ledger assertion despite HTTP 201; conformant negative control is
not evidence of a valid charge. Missing/duplicate/wrong-source/wrong-hash/
malformed or native failed/skipped scoped cases cannot conform. Candidate-
controlled evidence and caller-supplied hashes alone are insufficient; the
protected adapter must independently bind source, actual workflow/run/attempt,
runner raw report/event identities, source spans, and approved prior registry.

No activation, no release eligibility, no PG/Neon/production claim. Catalog
regeneration and protected native integration are separate steps.

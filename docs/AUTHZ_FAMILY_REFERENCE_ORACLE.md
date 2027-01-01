# Authorization-family independent reference oracle

**Review candidate only. Not integrated with CI, production, or a protected
release registry. No approval is asserted by this document or module.**

`qa-engine/authz_family_contract.py` independently computes expected outcomes
for reviewed synthetic authorization policies. It imports neither the candidate
application nor the candidate's authz policy/test helper. It requires the raw
native report and runner event bytes and externally supplied verified hashes,
an exact native revision, a separate prior-main policy revision, a reviewed
contract descriptor identity/digest, and independently pinned route and case
counts. Never construct those trust inputs from an untrusted candidate report
or candidate policy and treat the result as independent release attestation.

The descriptor has explicit rule types and route templates, roles/staff,
inventory classification, known gaps (must be empty), capture revision and
exact source sites. It deterministically expands to the exact mode/role/route
tuple set. For each observed case, it rejects unreviewed identities, duplicate,
extra or missing cases and malformed properties. It recomputes expected
authorization from independently reviewed rule types and actual not-denied
from observed status plus the fixed edge-404-shape boolean. It enforces working
handler status and owner success, compares the exact typed native events,
requires the original native business assertion sources and event order, and
requires successful setup/call/teardown for the same native case.

The report contains static synthetic identity labels and route templates,
numeric HTTP status, booleans and exact source—not real record IDs, tokens,
email or raw bodies. The edge 404 shape classification is a sanitized
observation, not independent raw-body attestation; its genuine producer must
be separately reviewed and bound to the exact capture revision. The caller
must establish trusted native artifact provenance, source-map review, receipt
state, and policy activation separately.

## Local demonstration (not native release evidence)

The prior main revision `89d22bf491f51a2b15e92af2b82f955d87295c4f` contains
104 policy routes, including 21 owner routes (1061 parameter tuples). The
candidate adds GET /qa/test-history (10 more tuples). The 105-route candidate
must not silently inherit prior-main approval.

Using a locally constructed, **unapproved** review-preview descriptor from
the exact prior-main policy text and supplied local artifact digests, the
saved synthetic authorization capture experiment's actual local JUnit/events
produced:

- 1061 expected / 1071 observed / 1061 conformant tuples.
- Overall incomplete: 10 unexpected/unreviewed native route tuples.
- Two intentionally wrong-policy, actually executed native failing controls
  were rejected; 0 verified.
- The local source capture and supplied digests demonstrate reference behavior,
  not a protected CI attestation or a full semantic coverage claim.

The reference module covers only the authorization family's reviewed business
predicates. It does not prove other suites, setup helper business semantics,
complete trace retention, production reliability or deployment readiness. No
registry is auto-generated or enrolled. Never enable a release gate solely
because this reference audit's fixture tests pass.

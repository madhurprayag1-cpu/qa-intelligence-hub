# Independent producer rehearsal (inactive)

This local, non-release rehearsal probes the actual candidate API from a
separate HTTP client. It freezes a synthetic two-row airport fixture and the
prior reviewed behavior from commit `89d22bf491f51a2b15e92af2b82f955d87295c4f`:
`backend/app/routers/airports.py` (SHA-256
`1739049be4bae192bb55cd69008260b931d2f5c383549d4d57f67bce9f4410fd`)
sorts by airport code and returns precisely the seven fields;
`backend/app/models/airport.py` (SHA-256
`5870b4364c0ddf18a08a4a7f16ccfcde23cd23a22621f96e5fbf62a69d20903e`)
defines the fixture schema. Both files were unchanged at candidate 443f380.
The observer creates a fresh SQLite database using fixed SQL and independently
chooses exact expected values, including boolean identity. No candidate test
or self-reported result is consumed. The probe emits digests, not body content. It requires exactly one JSON Content-Type
(with optional UTF-8 charset), one bounded Content-Length, no transfer or
content encoding, and a complete connection-close body with no surplus bytes.
Unsupported framing, redirects, header ambiguity and truncation fail closed.

Run only in an isolated synthetic checkout, with a fresh local SQLite file:
`python scripts/rehearse_independent_airport_probe.py --seed <new-local-db>`.
Start the candidate API on loopback with that database and environment=test,
AI_PROVIDER=mock, no inherited credentials, then run
`python scripts/rehearse_independent_airport_probe.py --port <port>`.
Stop the local process and remove its synthetic DB. A reversed ordering
mutation must return 200 but exit 1, even if a candidate self-report says PASS.

## Future protected native producer (not implemented or approved)

* A protected job resolves the immutable candidate SHA, reviewed harness SHA,
  prior policy/contract registry SHA and exact fixture definition; reject
  unapproved revisions, changed harness/fixture, or missing registry.
* Run reviewed harness outside the candidate container. The candidate gets
  only an immutable candidate image/build, synthetic DB/fixtures and constrained
  loopback network. No host socket, privileged mode, host mounts, runner
  credentials, artifact write path, production services, or external egress.
  Build dependencies must also be pinned and isolated; credentials must never
  be mounted into candidate build or runtime. Apply resource/time limits.
* Observer and artifact uploader run with separate identity/filesystem and
  candidate cannot modify either. Record exact checkout/tree, image digest,
  harness and fixture digest, run/job/attempt, native report and observation
  hashes. Authenticate producer independently and verify artifact bytes and
  canonical manifest before treating any case as verified. No candidate
  assertion, self-report, or arbitrary job artifact is itself authority.
* Reject missing identity, stale/mismatched revision, unsupported or malformed
  content, absent outcome and failed tests. Actual protected isolation and
  native workflow proof must be rehearsed; owner approval is needed for
  protected workflow/permissions/registry activation under existing policies.
  No new paid services are proposed. If CI isolation cannot be established in
  available free infrastructure, remain blocked.

Same-UID local subprocesses are NOT a security boundary, and a malicious
candidate could tamper with the local observer or DB. This is a narrow
functional rehearsal, not sandbox escape testing, native attestation, universal
semantic completeness, approval or release authorization.

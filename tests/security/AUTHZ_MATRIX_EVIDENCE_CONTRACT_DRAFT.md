# Authorization-matrix oracle template (review candidate only)

This is not an approved or activated semantic registry. It describes the future
independent validation of explicitly synthetic test identities, without deriving
the expected outcome from the observed outcome or trusting a candidate test's
self-reported expectation.

## Provenance and review boundary

- Prior main: `89d22bf491f51a2b15e92af2b82f955d87295c4f`.
- Prior main policy `tests/security/authz_matrix_policy.py` Git blob
  `875d5e540da067904ab5695c85c1d70dd5f37c93`; inventory
  `docs/SECURITY_ENDPOINT_INVENTORY.md` blob
  `cd19bcc9925c707034befdc871d7462f68e34f50`. These identify the expectation
  source, not an independently approved semantic-registry digest.
- Candidate starting revision `de613a3e32c7539c2701dc1207cc69a8bc128309`
  policy blob `78e6309e5e61dc78e621e370d5c148b7398c2d16`; inventory blob
  `9098a1ebe1a4203216ce337fb4fd2445005cbf2e`.
- Prior main contains 104 routes, 21 owner rows, 1,061 matrix parameter
  combinations. Candidate contains 105 routes and 1,071 combinations: the only
  additional route policy is GET /qa/test-history (public read-only; 10 cases).
  Review those 10 separately; they do not inherit a prior-main contract.
- Neither source authorizes an automatic production deployment.

## Template

Expand the independently reviewed route table deterministically into exact
(mode, HTTP route template, synthetic identity label) tuples, with the five
ordinary identities in both edge and app modes, plus the other-passenger
identity for app owner routes. Reject unmatched, duplicate, missing, newly
introduced or removed tuples. Keep the separate inventory and support tests in
the required test registry; do not count them as matrix parameter cases.

| Conditional required comparison | Independent expected source |
| --- | --- |
| Observed not-denied equals expected allowed | reviewed prior-main authorization policy and endpoint inventory |
| Allowed call returns a working handler result | actual status <500 excluding 405/429, only for allowed branches |
| App owner/admin/staff permitted call succeeds | actual status in [200, 299] for allowed owner-policy branches |

Recompute observed denial independently from the recorded numeric HTTP status
and sanitized exact-edge-not-found-shape boolean: 401/403 deny; app mode
owner-record 404 denies; edge 404 denies only if the body equals the fixed
public `{"detail":"Not found"}` shape. Do not treat an arbitrary 404 as a
denial. An allowed authorization probe need not be business success (wrong-type
request bodies intentionally yield 422); preserve the owner-route 2xx assertion.

Pin the approved policy content, template/evaluator digest and source sites in
a protected prior-main trust record. Bind every observation and comparison to
the same exact native run, revision, testcase, call attempt, source path/line,
report digest and event digest. Verify native setup/call/teardown, applicable
branch-specific comparisons and exact full event inventory; reject unsupported
or truncated evidence. Recompute the expected outcomes from the pinned policy,
not the candidate `expected_allowed` event field. The existing v1 typed
equality verifier and public snapshot do **not** independently verify the
additional JUnit `qa_authz_observation_v1` properties; they remain partial
proof, to be joined in a separately reviewed verifier. No trusted registry
has been generated from these observations.

Known-gap cases are expressly not proof that security passed: they must block
the independent security contract until repaired/reviewed. The tested source
currently configures zero known gaps.

## Negative controls required before activation

- Expected denial but real allowed, expected allowed but real denied.
- Allowed handler status 429 or 5xx; wrong shape of edge 404.
- Unauthorized identity swapped or invalid tuple, missing/extra/duplicate case.
- New route without prior-main policy coverage, modified/oracle digest mismatch.
- Missing source, fixture failure, failed attempt/retry, omitted/extra comparison,
  stale or truncated event, mixed report/runner revision.

No credential, actual record ID, user email, raw request, response or body
content is published in the added observation. Public metadata carries only
static reviewed route templates, synthetic identity labels, numeric HTTP
status, and booleans. The raw native JUnit property is retained in the
revision-bound report for future independent verification; the current snapshot
shows boolean comparison evidence only.

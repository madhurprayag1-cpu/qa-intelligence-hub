# Review-only native family diagnostic

Run `python3 -I scripts/native_family_diagnostic.py --sha EXACT_MAIN_SHA`
from a separately reviewed checkout with authenticated read-only GitHub access
(`contents:read`, `checks:read`, `actions:read`). No publisher, workflow,
release-flag or protected environment is modified. The command requires
the exact successful main-native check manifest, CI attempt and jobs;
the original backend archive digest is checked against GitHub's API,
and the report/event manifest is independently rebuilt. Exact reviewed
capture source blob IDs are fetched by commit and verified against bytes.
No registry is enrolled and release_authorized and producer_attested are
always false, regardless of diagnostic conformance.

The authorization family remains unavailable until a separately reviewed
exact-revision descriptor is supplied through a future protected source.
Do not create one from the candidate and feed its self-computed digest
back as approval. A descriptor pinned to the future candidate commit SHA
cannot be committed in that same candidate; separate immutable policy and
source-blob approval from native attempt/revision binding, or obtain a
protected post-commit receipt.

The threshold/seat families are unavailable when candidate source blobs
are unreviewed, and blocked for missing, duplicate or mismatched native
observations. Seat properties only count as review-conformant when raw
PostgreSQL case results and exact reviewed source match. The main CI
artifact from before the observation code contains neither property.
No protected external execution occurred here.

Native artifact integrity is not native producer honesty. Before actual
release activation use an independently pinned, protected workflow/harness
with trusted test source, registry and verifier, running candidate code
as isolated service/process without access to the trusted output,
credentials or harness. Bind the protected run/job/attempt, source revision
and raw artifact digest, all inventory IDs and failure outcomes. Current
production gate intentionally remains unchanged: its typed-comparison
parser deliberately rejects unknown event kinds and cannot yet consume
the threshold family observation event or DB property-only family.
Never relax the production gate or count review-only conformance as
full semantic proof.

Local review example: actual #409 main run 53109372597 attempt 1 backend
artifact 18389312784 (4,911,300 bytes), SHA-256
`d8d84a2dde4848eab110a61353ba2624870b4926f2922e2c85c802520d2831a1`;
recomputed manifest covers 7,237 native backend passes. Raw report and
event SHA-256 were verified through a connector-supplied byte bridge.
The local CLI lacks an authenticated gh session; this was not a native
protected workflow execution. All three families were reported unavailable;
no independently approved coverage was claimed.

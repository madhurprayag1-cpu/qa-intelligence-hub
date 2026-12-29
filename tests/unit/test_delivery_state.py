import unittest
from delivery.state import DeliveryState, advance, initial_state


class StateTests(unittest.TestCase):
    def test_state_does_not_mutate_and_rejects_repeat(self):
        first = initial_state("a" * 64)
        next_state = advance(first, "PLANNED", "b" * 64)
        self.assertEqual(first.stage, "INTAKE")
        self.assertEqual(next_state.completed, (("PLANNED", "b" * 64),))
        with self.assertRaises(ValueError):
            advance(next_state, "PLANNED", "b" * 64)
        with self.assertRaises(ValueError):
            advance(first, "REVIEWED", "b" * 64)

    def test_restart_preserves_progress(self):
        s = advance(initial_state("c" * 64), "PLANNED", "d" * 64)
        self.assertEqual(DeliveryState.from_dict(s.to_dict()), s)

    def test_invalid_artifact_digest_and_terminal_state_rejected(self):
        s = initial_state("a" * 64)
        with self.assertRaises(ValueError):
            advance(s, "PLANNED", "invalid")
        stopped = advance(s, "BLOCKED", "b" * 64)
        with self.assertRaises(ValueError):
            advance(stopped, "PLANNED", "b" * 64)


class VerifiedResumeTests(unittest.TestCase):
    def _checkpoint(self):
        from hashlib import sha256
        from delivery.state import TrustedArtifact

        requirement, base, candidate, source = "a" * 64, "b" * 40, "c" * 40, "trusted-run-1"
        state = initial_state(requirement)
        records = []
        for stage, content in (("PLANNED", b"plan"), ("PATCHED", b"patch"), ("TESTED", b"junit")):
            state = advance(state, stage, sha256(content).hexdigest())
            records.append(
                TrustedArtifact(stage, requirement, base, candidate if stage == "TESTED" else None, source, content)
            )
        context = dict(
            expected_requirement_digest=requirement,
            expected_base_sha=base,
            expected_candidate_sha=candidate,
            trusted_source_id=source,
        )
        return state, records, context

    def test_resume_verifies_actual_artifacts_without_replay_authority(self):
        from delivery.state import verify_resume

        state, records, context = self._checkpoint()
        resumed = verify_resume(state.to_dict(), artifacts=records, **context)
        self.assertEqual(resumed.state, state)
        self.assertFalse(resumed.replay_authorized)

    def test_resume_rejects_forged_hash_and_missing_artifact(self):
        from delivery.state import verify_resume

        state, records, context = self._checkpoint()
        forged = state.to_dict()
        forged["completed"][-1][1] = "f" * 64
        self.assertEqual(DeliveryState.from_dict(forged).stage, "TESTED")
        for saved, artifacts in (
            (forged, records),
            (state.to_dict(), records[:-1]),
            (state.to_dict(), records + [records[-1]]),
        ):
            with self.subTest(saved=saved), self.assertRaises(ValueError):
                verify_resume(saved, artifacts=artifacts, **context)

    def test_resume_rejects_wrong_context_or_untrusted_source(self):
        from dataclasses import replace
        from delivery.state import verify_resume

        state, records, context = self._checkpoint()
        for field, value in (
            ("requirement_digest", "d" * 64),
            ("base_sha", "d" * 40),
            ("candidate_sha", "d" * 40),
            ("source_id", "untrusted-run"),
            ("content", b"different artifact"),
        ):
            tampered = records[:-1] + [replace(records[-1], **{field: value})]
            with self.subTest(field=field), self.assertRaises(ValueError):
                verify_resume(state.to_dict(), artifacts=tampered, **context)
        with self.assertRaises(ValueError):
            verify_resume(state.to_dict(), artifacts=records, **(context | {"expected_requirement_digest": "d" * 64}))
        with self.assertRaises(ValueError):
            verify_resume(state.to_dict(), artifacts=records, **(context | {"expected_candidate_sha": None}))


def _envelope_payload():
    return {
        "schema_version": 1,
        "repository": "madhurprayag1-cpu/qa-intelligence-hub",
        "owner_login": "madhurprayag1-cpu",
        "issue_number": 17,
        "requirement_digest": "a" * 64,
        "base_sha": "b" * 40,
        "test_source_sha": "c" * 40,
        "acceptance_count": 2,
        "expected_coverage": [
            {"criterion_index": 0, "case_ids": [["trusted.unit", "first"]]},
            {"criterion_index": 1, "case_ids": [["trusted.unit", "second"]]},
        ],
        "approved_paths": ["tests/unit/test_demo.py"],
        "sandbox_image": "ghcr.io/madhurprayag1-cpu/qa-intelligence-hub-autosdlc-sandbox@sha256:" + "d" * 64,
        "provider_budget": {
            "provider_name": "openai",
            "model": "approved-model-v1",
            "max_input_bytes": 32000,
            "max_input_tokens": 1000,
            "max_output_tokens": 100,
            "max_total_tokens": 1100,
            "max_patch_bytes": 16000,
            "timeout_seconds": 60,
            "max_cost_microusd": 10000,
            "input_rate_microusd_per_million": 1_000_000,
            "output_rate_microusd_per_million": 2_000_000,
        },
        "policy_digest": "e" * 64,
        "authorization_id": "owner-approval-1",
        "attempt": 1,
        "issued_at": "2026-12-30T00:00:00Z",
        "expires_at": "2026-12-30T01:00:00Z",
    }


def _time(hour=0, minute=30):
    from datetime import datetime, UTC

    return datetime(2026, 12, 30, hour, minute, tzinfo=UTC)


def _verify_envelope(envelope, *, approved_digest=None, now=None):
    from delivery.state import verify_execution_envelope

    data = _envelope_payload()
    return verify_execution_envelope(
        envelope,
        approved_envelope_digest=approved_digest or envelope.digest,
        expected_requirement_digest=data["requirement_digest"],
        expected_base_sha=data["base_sha"],
        expected_test_source_sha=data["test_source_sha"],
        expected_acceptance_count=data["acceptance_count"],
        trusted_policy_digest=data["policy_digest"],
        trusted_authorization_id=data["authorization_id"],
        now=now or _time(),
    )


class ExecutionEnvelopeTests(unittest.TestCase):
    def test_canonical_envelope_is_immutable_and_stable(self):
        import json
        from delivery.state import ExecutionEnvelope

        data = _envelope_payload()
        envelope = ExecutionEnvelope.from_dict(data)
        reversed_fields = dict(reversed(list(data.items())))
        equivalent = ExecutionEnvelope.from_json(json.dumps(reversed_fields))
        self.assertEqual(envelope.digest, equivalent.digest)
        self.assertEqual(envelope.reservation_id, equivalent.reservation_id)
        self.assertEqual(len(envelope.reservation_id), 64)
        returned = envelope.to_dict()
        returned["provider_budget"]["model"] = "changed"
        data["approved_paths"].append("tests/unit/test_other.py")
        self.assertEqual(envelope.to_dict(), _envelope_payload())
        self.assertEqual(_verify_envelope(envelope), envelope)

    def test_changed_model_paths_case_ids_or_sandbox_require_new_approval(self):
        from delivery.state import ExecutionEnvelope

        original = ExecutionEnvelope.from_dict(_envelope_payload())
        for field, value in (
            ("approved_paths", ["tests/unit/test_other.py"]),
            (
                "expected_coverage",
                [
                    {"criterion_index": 0, "case_ids": [["trusted.unit", "other"]]},
                    {"criterion_index": 1, "case_ids": [["trusted.unit", "second"]]},
                ],
            ),
            ("sandbox_image", original.to_dict()["sandbox_image"][:-64] + "f" * 64),
            ("provider_budget", original.to_dict()["provider_budget"] | {"model": "different-model"}),
            ("provider_budget", original.to_dict()["provider_budget"] | {"input_rate_microusd_per_million": 2_000_000}),
        ):
            replacement = ExecutionEnvelope.from_dict(_envelope_payload() | {field: value})
            with self.subTest(field=field):
                self.assertNotEqual(replacement.digest, original.digest)
                self.assertNotEqual(replacement.reservation_id, original.reservation_id)
                with self.assertRaises(ValueError):
                    _verify_envelope(replacement, approved_digest=original.digest)

    def test_strict_schema_rejects_unknown_duplicate_and_ambiguous_fields(self):
        import json
        from delivery.state import ExecutionEnvelope

        data = _envelope_payload()
        for changed in (
            data | {"unknown": 1},
            {key: value for key, value in data.items() if key != "policy_digest"},
            data | {"attempt": True},
            data | {"owner_login": "someone-else"},
            data | {"sandbox_image": "example/sandbox:latest"},
            data | {"approved_paths": ["tests/unit/test_demo.py", "tests/unit/test_demo.py"]},
            data | {"approved_paths": ["frontend/src/generated/types.ts"]},
            data | {"expected_coverage": data["expected_coverage"][:1]},
            data | {"provider_budget": data["provider_budget"] | {"max_output_tokens": True}},
            data | {"provider_budget": data["provider_budget"] | {"provider_name": "unknown"}},
            data | {"provider_budget": data["provider_budget"] | {"api_key": "not-authorized"}},
            data | {"expires_at": "2026-12-30T00:00:00Z"},
            data | {"expires_at": "2026-12-30T01:00:00+00:00"},
        ):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                ExecutionEnvelope.from_dict(changed)
        duplicate = json.dumps(data)[:-1] + ',"attempt":2}'
        with self.assertRaises(ValueError):
            ExecutionEnvelope.from_json(duplicate)

    def test_expired_and_untrusted_context_block_even_matching_envelope(self):
        from delivery.state import ExecutionEnvelope

        envelope = ExecutionEnvelope.from_dict(_envelope_payload())
        with self.assertRaises(ValueError):
            _verify_envelope(envelope, now=_time(1, 0))
        for field, value in (
            ("requirement_digest", "f" * 64),
            ("base_sha", "f" * 40),
            ("test_source_sha", "f" * 40),
            ("policy_digest", "f" * 64),
            ("authorization_id", "other-owner-approval"),
        ):
            changed = ExecutionEnvelope.from_dict(_envelope_payload() | {field: value})
            with self.subTest(field=field), self.assertRaises(ValueError):
                _verify_envelope(changed)


class ReservationTests(unittest.TestCase):
    def _reserved(self):
        from delivery.state import ExecutionEnvelope, new_reservation, transition_reservation

        envelope = _verify_envelope(ExecutionEnvelope.from_dict(_envelope_payload()))
        pending = new_reservation(envelope)
        self.assertEqual(pending.phase, "UNRESERVED")
        self.assertEqual(pending.reservation_id, envelope.reservation_id)
        self.assertFalse(pending.replay_authorized)
        reserved = transition_reservation(
            pending, envelope, phase="RESERVED", claim_id="trusted-atomic-claim", now=_time()
        )
        return envelope, pending, reserved

    def test_reservation_is_single_use_and_requires_same_claim(self):
        from delivery.state import transition_reservation

        envelope, pending, reserved = self._reserved()
        self.assertFalse(reserved.replay_authorized)
        for current, phase, claim in (
            (reserved, "RESERVED", "trusted-atomic-claim"),
            (reserved, "UNKNOWN_SPEND", "wrong-claim"),
            (pending, "COMPLETED", "trusted-atomic-claim"),
        ):
            with self.subTest(phase=phase), self.assertRaises(ValueError):
                transition_reservation(current, envelope, phase=phase, claim_id=claim, now=_time())
        unknown = transition_reservation(
            reserved, envelope, phase="UNKNOWN_SPEND", claim_id="trusted-atomic-claim", now=_time(2, 0)
        )
        self.assertFalse(unknown.replay_authorized)
        with self.assertRaises(ValueError):
            transition_reservation(unknown, envelope, phase="RESERVED", claim_id="second-claim", now=_time())
        with self.assertRaises(ValueError):
            transition_reservation(
                pending, envelope, phase="RESERVED", claim_id="trusted-atomic-claim", now=_time(1, 0)
            )

    def test_completed_requires_measured_usage_within_bound_and_matching_estimate(self):
        from delivery.state import transition_reservation

        envelope, _, reserved = self._reserved()
        for usage in (
            None,
            {"input_tokens": 100, "output_tokens": 10, "estimated_cost_microusd": 119},
            {"input_tokens": 100, "output_tokens": 101, "estimated_cost_microusd": 302},
            {"input_tokens": True, "output_tokens": 10, "estimated_cost_microusd": 21},
        ):
            with self.subTest(usage=usage), self.assertRaises(ValueError):
                transition_reservation(
                    reserved, envelope, phase="COMPLETED", claim_id="trusted-atomic-claim", now=_time(), usage=usage
                )
        done = transition_reservation(
            reserved,
            envelope,
            phase="COMPLETED",
            claim_id="trusted-atomic-claim",
            now=_time(),
            usage={"input_tokens": 100, "output_tokens": 10, "estimated_cost_microusd": 120},
        )
        self.assertEqual(done.phase, "COMPLETED")
        self.assertFalse(done.replay_authorized)

    def test_another_attempt_requires_distinct_new_owner_approved_envelope(self):
        from delivery.state import ExecutionEnvelope, next_attempt_reservation, transition_reservation

        envelope, _, reserved = self._reserved()
        unknown = transition_reservation(
            reserved, envelope, phase="UNKNOWN_SPEND", claim_id="trusted-atomic-claim", now=_time()
        )
        replacement = ExecutionEnvelope.from_dict(
            _envelope_payload() | {"attempt": 2, "authorization_id": "owner-approval-2"}
        )
        for previous, candidate, approved in (
            (unknown, envelope, envelope.digest),
            (unknown, replacement, envelope.digest),
            (reserved, replacement, replacement.digest),
            (unknown, ExecutionEnvelope.from_dict(_envelope_payload() | {"attempt": 2}), None),
        ):
            with self.subTest(candidate=candidate), self.assertRaises(ValueError):
                next_attempt_reservation(
                    previous, envelope, candidate, approved_replacement_digest=approved or candidate.digest, now=_time()
                )
        next_reservation = next_attempt_reservation(
            unknown, envelope, replacement, approved_replacement_digest=replacement.digest, now=_time()
        )
        self.assertEqual(next_reservation.phase, "UNRESERVED")
        self.assertEqual(next_reservation.attempt, 2)
        self.assertNotEqual(next_reservation.reservation_id, unknown.reservation_id)
        self.assertFalse(next_reservation.replay_authorized)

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

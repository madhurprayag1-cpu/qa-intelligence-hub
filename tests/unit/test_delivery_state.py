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

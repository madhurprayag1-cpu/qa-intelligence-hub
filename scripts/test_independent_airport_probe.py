"""Standalone observer controls, not candidate test results."""

import json
import unittest

import rehearse_independent_airport_probe as probe


class ObserverControls(unittest.TestCase):
    def test_correct_response(self):
        result = probe.inspect_response(200, json.dumps(probe.EXPECTED).encode())
        self.assertTrue(result["matches"])
        self.assertFalse(result["producer_attested"])
        self.assertFalse(result["release_authorized"])

    def test_fail_closed(self):
        expected = json.dumps(probe.EXPECTED).encode()
        cases = [
            (503, expected),
            (200, b'{"x":1,"x":2}'),
            (200, b"NaN"),
            (200, b"[" + b" " * 8192),
            (200, json.dumps([dict(probe.EXPECTED[0], active=1), probe.EXPECTED[1]]).encode()),
            (200, json.dumps(list(reversed(probe.EXPECTED))).encode()),
        ]
        for status, body in cases:
            with self.subTest(status=status):
                result = probe.inspect_response(status, body)
                self.assertFalse(result["matches"])
                self.assertFalse(result["producer_attested"])
                self.assertFalse(result["release_authorized"])


if __name__ == "__main__":
    unittest.main()

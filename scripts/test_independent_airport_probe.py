"""Standalone observer controls, not candidate test results."""

import http.client
import json
import socketserver
import threading
import unittest

import rehearse_independent_airport_probe as probe


class ObserverControls(unittest.TestCase):
    def wire_probe(self, headers, body, status=b"200 OK"):
        payload = b"HTTP/1.1 " + status + b"\r\n" + headers + b"\r\n\r\n" + body

        class Handler(socketserver.BaseRequestHandler):
            def handle(self):
                self.request.recv(8192)
                self.request.sendall(payload)

        with socketserver.TCPServer(("127.0.0.1", 0), Handler) as server:
            worker = threading.Thread(target=server.handle_request)
            worker.start()
            try:
                try:
                    return probe.probe(server.server_address[1])["matches"]
                except (ValueError, OSError, http.client.HTTPException):
                    return False
            finally:
                worker.join(timeout=7)

    def test_real_http_rejects_ambiguous_framing(self):
        expected = json.dumps(probe.EXPECTED).encode()
        size = str(len(expected)).encode()
        good = b"Content-Type: application/json\r\nContent-Length: " + size
        self.assertTrue(self.wire_probe(good, expected))
        self.assertTrue(
            self.wire_probe(good.replace(b"application/json", b"application/json; charset=UTF-8"), expected)
        )
        cases = [
            (good.replace(b"application/json", b"text/plain"), expected, b"200 OK"),
            (good.replace(size, str(len(expected) + 1).encode()), expected, b"200 OK"),
            (good, expected + b"x", b"200 OK"),
            (good + b"\r\nContent-Length: " + size, expected, b"200 OK"),
            (good + b"\r\nTransfer-Encoding: chunked", expected, b"200 OK"),
            (good + b"\r\nContent-Type: application/json", expected, b"200 OK"),
            (good, expected, b"302 Found"),
            (good.replace(size, b"8193"), expected + b" " * (8193 - len(expected)), b"200 OK"),
            (b"Content-Type: application/json", expected, b"200 OK"),
        ]
        for index, (headers, body, status) in enumerate(cases):
            with self.subTest(case=index):
                self.assertFalse(self.wire_probe(headers, body, status))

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

"""Bounded transport controls; real native workflow remains owner-dispatched."""

import io
from urllib.error import HTTPError

import pytest

from delivery.external_actions_transport import ActionsReadTransport, verify_controller_run
from test_external_consumer_native import NativeFixture, RUN
from test_external_consumer_preflight import BASE, NOW

ROOT = "repos/madhurprayag1-cpu/qa-intelligence-hub"
TOKEN = "synthetic-read-token"


class Reply(io.BytesIO):
    def __init__(self, data, *, status=200, headers=None):
        super().__init__(data)
        self.status = status
        self.headers = headers or {}


class Opener:
    def __init__(self, replies):
        self.calls = []
        self.replies = iter(replies)

    def open(self, request, *, timeout):
        self.calls.append(request)
        reply = next(self.replies)
        if isinstance(reply, Exception):
            raise reply
        return reply


def transport(replies):
    reader = ActionsReadTransport(TOKEN)
    opener = Opener(replies)
    reader._opener = opener
    return reader, opener


def test_fixed_https_api_and_auth_header():
    reader, opener = transport([Reply(b'{"id": 10}')])
    assert reader.get(f"{ROOT}/actions/runs/10", max_bytes=100) == {"id": 10}
    req = opener.calls[0]
    assert req.full_url == f"https://api.github.com/{ROOT}/actions/runs/10"
    assert req.get_header("Authorization") == f"Bearer {TOKEN}"
    assert req.get_method() == "GET"


@pytest.mark.parametrize("endpoint", ["https://evil.invalid", f"{ROOT}/../other", f"{ROOT}/branches?bad=1"])
def test_unapproved_api_endpoints_fail_without_io(endpoint):
    reader, opener = transport([])
    with pytest.raises(ValueError):
        reader.get(endpoint, max_bytes=100)
    assert not opener.calls


@pytest.mark.parametrize("body", [b'{"x":1,"x":2}', b'{"x":NaN}', b"x" * 101])
def test_duplicate_nonfinite_and_oversize_are_rejected(body):
    reader, _ = transport([Reply(body)])
    with pytest.raises(ValueError):
        reader.get(f"{ROOT}/actions/runs/10", max_bytes=100)


def redirect(url):
    return HTTPError("https://api.github.com/artifact", 302, "redirect", {"Location": url}, io.BytesIO())


def test_artifact_download_uses_exact_id_and_strips_authorization():
    reader, opener = transport(
        [
            redirect("https://runner.blob.core.windows.net/opaque?sig=synthetic"),
            Reply(b"PK_test"),
        ]
    )
    assert reader.download_archive(30, max_bytes=100) == b"PK_test"
    a, b = opener.calls
    assert a.full_url.endswith("/actions/artifacts/30/zip")
    assert a.get_header("Authorization") == f"Bearer {TOKEN}"
    assert b.get_header("Authorization") is None


@pytest.mark.parametrize(
    "url",
    [
        "https://evilhacker.invalid",
        "https://runner.blob.core.windows.net.evil.invalid/x",
        "http://runner.blob.core.windows.net/x",
        "https://runner.blob.core.windows.net:444/x",
        "https://evil@runner.blob.core.windows.net/x",
    ],
)
def test_bad_redirect_denied_without_second_request(url):
    reader, opener = transport([redirect(url)])
    with pytest.raises(ValueError):
        reader.download_archive(30, max_bytes=100)
    assert len(opener.calls) == 1


def test_second_redirect_is_never_followed():
    reader, opener = transport(
        [
            redirect("https://runner.blob.core.windows.net/file?sig=synthetic"),
            redirect("https://evil.invalid"),
        ]
    )
    with pytest.raises(ValueError):
        reader.download_archive(30, max_bytes=100)
    assert len(opener.calls) == 2


def controller():
    native = NativeFixture()
    record = native.responses[RUN]
    record.update({"path": ".github/workflows/external-task-verify.yml", "status": "in_progress", "conclusion": None})
    return record


def test_controller_run_exact_dispatch_validation():
    record = controller()
    assert verify_controller_run(record, run_id=10, trusted_base=BASE, now=NOW)
    for field, value in (
        ("event", "pull_request"),
        ("run_attempt", 2),
        ("actor", {**record["actor"], "id": 0}),
        ("triggering_actor", {**record["triggering_actor"], "id": 0}),
        ("head_sha", "b" * 40),
        ("path", ".github/workflows/requirement-delivery.yml"),
        ("status", "completed"),
    ):
        assert not verify_controller_run({**record, field: value}, run_id=10, trusted_base=BASE, now=NOW)

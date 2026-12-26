"""Bad JSON values get a small 422 that never repeats the request.

JSON has no NaN or Infinity, and half an emoji (a lone surrogate such as
``\\ud83d``) cannot be written as UTF-8, but Python's parser accepts all of
them. Every route with a body must refuse them with the documented
``HTTPValidationError`` shape, and the answer carries only ``loc``, ``msg``
and ``type``: never the submitted value, whatever its size.
"""

import asyncio
import json
import secrets

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.core.errors import (
    MAX_ERROR_TEXT_CHARS,
    MAX_VALIDATION_ERRORS,
    StrictJsonBodyMiddleware,
    register_error_handlers,
)
from app.main import app
from domains.telecom.factories import PlanFactory
from tests.conftest import auth_headers

SECRET = "S3cret-value-that-must-stay-out"  # noqa: S105 - synthetic marker
SMALL_ANSWER_BYTES = 20_000

BAD_VALUES = {
    "nan": "NaN",
    "infinity": "Infinity",
    "minus-infinity": "-Infinity",
    "too-large-float": "1e999",
    "half-emoji": '"\\ud83d"',
    "half-emoji-key": '{"\\ude00": 1}',
}


def _json_body_routes() -> list[tuple[str, str, list[str]]]:
    """(method, path, declared top-level fields) of every operation with a JSON body."""
    spec = app.openapi()
    routes = []
    for path, operations in spec["paths"].items():
        for method, operation in operations.items():
            content = operation.get("requestBody", {}).get("content", {})
            if "application/json" not in content:
                continue
            schema = content["application/json"]["schema"]
            if "$ref" in schema:
                schema = spec["components"]["schemas"][schema["$ref"].rsplit("/", 1)[-1]]
            routes.append((method.upper(), path, sorted(schema.get("properties", {}))))
    return routes


def _send(client, method: str, path: str, raw: str | bytes, **headers: str):
    return client.request(
        method,
        path,
        content=raw,
        headers={**auth_headers("qa@qahub.io"), "Content-Type": "application/json", **headers},
    )


def _assert_clean_422(response) -> list[dict]:
    assert response.status_code == 422, response.text[:300]
    detail = response.json()["detail"]
    assert isinstance(detail, list) and detail
    for item in detail:
        assert set(item) == {"loc", "msg", "type"}
        assert isinstance(item["loc"], list)
    assert len(response.content) < SMALL_ANSWER_BYTES
    return detail


@pytest.mark.parametrize("value", BAD_VALUES.values(), ids=BAD_VALUES.keys())
def test_every_route_with_a_body_refuses_the_value(client, value):
    routes = _json_body_routes()
    assert len(routes) >= 40, "the OpenAPI document lists fewer body routes than expected"

    wrong = []
    for method, path, fields in routes:
        every_field = "{" + ", ".join(f"{json.dumps(name)}: {value}" for name in fields or ["value"]) + "}"
        for raw in (value, every_field):
            response = _send(client, method, path.replace("{", "").replace("}", ""), raw)
            if response.status_code != 422 or any(set(e) != {"loc", "msg", "type"} for e in response.json()["detail"]):
                wrong.append((method, path, raw[:60], response.status_code, response.text[:120]))
    assert wrong == []


@pytest.mark.parametrize(
    "raw",
    [
        pytest.param('{"policy_name": "PRODUCTION_STRICT", "metadata": {"a": [{"b": NaN}]}}', id="nested-nan"),
        pytest.param('{"policy_name": "PRODUCTION_STRICT", "metadata": {"a": "x\\ud83d"}}', id="nested-half-emoji"),
        pytest.param('{"policy_name": "PRODUCTION_STRICT", "security_compliance_rate": 1e999}', id="optional-float"),
        pytest.param(
            b'{"policy_name": "PRODUCTION_STRICT", "metadata": {"a": "\xed\xa0\xbd"}}', id="raw-surrogate-bytes"
        ),
        pytest.param('{"policy_name": "PRODUCTION_STRICT", "metadata": {"a": NaN}}'.encode("utf-16"), id="utf-16"),
    ],
)
def test_value_inside_free_form_data_is_refused(client, raw):
    [error] = _assert_clean_422(_send(client, "POST", "/quality-gate/evaluate", raw))
    field = "security_compliance_rate" if b"compliance_rate" in _as_bytes(raw) else "metadata"
    assert error["loc"] == ["body", field]


def _as_bytes(raw: str | bytes) -> bytes:
    return raw if isinstance(raw, bytes) else raw.encode()


@pytest.mark.parametrize(
    "raw, loc",
    [
        ('{"valueQuantity": {"value": NaN}}', ["body", "valueQuantity", "value"]),
        ('{"code": {"coding": [{"code": "a"}, {"display": "\\ud83d"}]}}', ["body", "code", "coding", 1, "display"]),
        # Only the text is bad for a text error and only the number for a number error.
        ('{"status": "\\ud83d", "valueQuantity": {"value": NaN}}', ["body", "valueQuantity", "value"]),
        # A key the caller made up can be private data: the location stops before it.
        ('{"valueQuantity": {"Jane Roe": {"value": NaN}}}', ["body", "valueQuantity"]),
        ('{"Jane Roe": NaN}', ["body"]),
        ('{"status": "final", "Jane\\ud83d": 1}', ["body"]),
        ("NaN", ["body"]),
    ],
)
def test_answer_names_the_field_but_no_key_the_caller_made_up(client, raw, loc):
    response = _send(client, "POST", "/healthcare/observations", raw)
    [error] = _assert_clean_422(response)
    assert error["loc"] == loc
    assert "Jane" not in response.text


def test_whole_emoji_and_normal_numbers_still_pass(client):
    raw = '{"policy_name": "PRODUCTION_STRICT", "total_tests": 1, "passed_tests": 1, "metadata": {"a": "\\ud83d\\ude00", "b": 1.5e300}}'
    response = _send(client, "POST", "/quality-gate/evaluate", raw)
    assert response.status_code == 200, response.text


# --- the submitted password ---------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        pytest.param({"password": SECRET}, id="email-missing"),
        pytest.param({"email": "not-an-email", "password": SECRET}, id="email-invalid"),
        pytest.param({"email": "qa@qahub.io", "password": [SECRET]}, id="password-wrong-type"),
        pytest.param({"email": "qa@qahub.io", "password": {"value": SECRET}}, id="password-object"),
        pytest.param([{"email": "qa@qahub.io", "password": SECRET}], id="list-body"),
        pytest.param(SECRET, id="text-body"),
    ],
)
def test_login_422_never_repeats_the_password(client, body):
    response = client.post("/auth/login", json=body)
    _assert_clean_422(response)
    assert SECRET not in response.text


@pytest.mark.parametrize(
    "raw, content_type",
    [
        pytest.param('{"password": "%s", "email": NaN}' % SECRET, "application/json", id="nan-email"),
        pytest.param('{"password": "%s", "email": ' % SECRET, "application/json", id="broken-json"),
        pytest.param('{"password": "%s"}' % SECRET, "text/plain", id="not-sent-as-json"),
    ],
)
def test_login_422_for_a_raw_body_never_repeats_the_password(client, raw, content_type):
    response = client.post("/auth/login", content=raw, headers={"Content-Type": content_type})
    _assert_clean_422(response)
    assert SECRET not in response.text


# --- submitted phone numbers and SIM identities -------------------------------


def _subscriber_body(**sim: str) -> dict:
    n = secrets.randbelow(10**9)
    return {
        "subscriber_id": f"SUB-BADVAL-{n:09d}",
        "msisdn": f"+1212{n:09d}",
        "sim": {"iccid": f"89014{n:014d}", "imsi": f"310260{n:09d}", **sim},
        "plan": PlanFactory.get_plan("PLAN-PREPAID-STARTER").model_dump(mode="json"),
    }


@pytest.mark.parametrize(
    "body, loc, message, submitted",
    [
        pytest.param(
            {**_subscriber_body(), "msisdn": "+1 415 555 0177"},
            ["body", "msisdn"],
            "Value error, MSISDN must follow E.164 international format (e.g. +14155550199)",
            "415 555 0177",
            id="msisdn",
        ),
        pytest.param(
            _subscriber_body(iccid="8901-4100-0000-0177"),
            ["body", "sim", "iccid"],
            "Value error, ICCID must be between 18 and 22 digits",
            "8901-4100",
            id="iccid",
        ),
        pytest.param(
            _subscriber_body(imsi="31026000000017"),
            ["body", "sim", "imsi"],
            "Value error, IMSI must be exactly 15 digits",
            "31026000000017",
            id="imsi",
        ),
    ],
)
def test_new_line_422_never_repeats_the_identifier(client, body, loc, message, submitted):
    response = _send(client, "POST", "/telecom/subscribers", json.dumps(body))
    assert _assert_clean_422(response) == [{"loc": loc, "msg": message, "type": "value_error"}]
    assert submitted not in response.text


@pytest.mark.parametrize("field, value", [("new_iccid", "8901-4100-0000-0177"), ("new_imsi", "31026000000017")])
def test_sim_swap_422_never_repeats_the_identifier(client, field, value):
    line = _subscriber_body()
    assert _send(client, "POST", "/telecom/subscribers", json.dumps(line)).status_code == 201
    swap = {"new_iccid": "8901410000000000177", "new_imsi": "310260000000177", field: value}
    response = _send(client, "POST", f"/telecom/subscribers/{line['msisdn']}/sim-swap", json.dumps(swap))
    [error] = _assert_clean_422(response)
    assert error["loc"] == ["body", field]
    assert value not in response.text


# --- size of the answer -------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        pytest.param({"changed_files": "x" * 1_000_000}, id="one-large-value"),
        pytest.param({"changed_files": [1] * 200_000}, id="many-wrong-items"),
        pytest.param([1] * 300_000, id="list-body"),
    ],
)
def test_one_megabyte_bad_body_gets_a_small_answer(client, body):
    _assert_clean_422(_send(client, "POST", "/qa/regression/impact", json.dumps(body)))


class _Item(BaseModel):
    scores: dict[str, int]


def _bare_client() -> TestClient:
    bare = FastAPI()
    register_error_handlers(bare)

    @bare.post("/scores")
    async def scores(payload: _Item):
        return payload

    @bare.post("/no-body")
    async def no_body():
        return {"ok": True}

    @bare.get("/read")
    async def read():
        return {"ok": True}

    return TestClient(bare, raise_server_exceptions=False)


def _post_scores(scores: dict):
    return _bare_client().post("/scores", json={"scores": scores})


def test_field_names_from_the_request_are_shortened():
    [error] = _assert_clean_422(_post_scores({"k" * 100_000: "x"}))
    assert error["loc"][:2] == ["body", "scores"]
    assert error["loc"][2] == "k" * MAX_ERROR_TEXT_CHARS + "..."


def test_field_names_up_to_the_limit_are_kept_whole():
    name = "k" * MAX_ERROR_TEXT_CHARS
    [error] = _assert_clean_422(_post_scores({name: "x"}))
    assert error == {
        "loc": ["body", "scores", name],
        "msg": "Input should be a valid integer, unable to parse string as an integer",
        "type": "int_parsing",
    }


def test_errors_beyond_the_limit_are_counted_not_listed():
    exact = _assert_clean_422(_post_scores({str(i): "x" for i in range(MAX_VALIDATION_ERRORS)}))
    assert len(exact) == MAX_VALIDATION_ERRORS
    assert {e["type"] for e in exact} == {"int_parsing"}

    more = _assert_clean_422(_post_scores({str(i): "x" for i in range(MAX_VALIDATION_ERRORS + 7)}))
    assert len(more) == MAX_VALIDATION_ERRORS + 1
    assert more[-1] == {"loc": ["body"], "msg": "7 more errors are not listed.", "type": "value_error.more_errors"}


# --- which requests are checked ----------------------------------------------


@pytest.mark.parametrize(
    "raw, error_type, message",
    [
        ('{"scores": {"a": NaN}}', "value_error.non_finite_number", "The body holds a number that is NaN or infinite."),
        (
            '{"scores": {"a": "\\ud83d"}}',
            "value_error.invalid_text",
            "The body holds text that is not valid Unicode (half of a surrogate pair).",
        ),
    ],
)
@pytest.mark.parametrize("content_type", ["application/json", "application/json; charset=utf-8", "application/ld+json"])
def test_answer_for_each_kind_of_bad_value(raw, error_type, message, content_type):
    response = _bare_client().post("/scores", content=raw, headers={"Content-Type": content_type})
    assert response.status_code == 422
    assert response.json() == {"detail": [{"loc": ["body", "scores"], "msg": message, "type": error_type}]}


@pytest.mark.parametrize(
    "method, path, headers",
    [
        ("GET", "/read", {"Content-Type": "application/json"}),
        ("POST", "/no-body", {"Content-Type": "text/plain"}),
        ("POST", "/no-body", {}),
    ],
)
def test_requests_that_carry_no_json_body_are_left_alone(method, path, headers):
    response = _bare_client().request(method, path, content="NaN", headers=headers)
    assert response.status_code == 200, response.text


@pytest.mark.parametrize("raw", ["", '{"scores": ', "[" * 100_000, "1" * 5_000])
def test_unreadable_json_is_left_to_the_framework(raw):
    # Broken syntax, nesting too deep, a number with too many digits: FastAPI
    # answers these itself (400 or 422), never a 500.
    response = _bare_client().post("/scores", content=raw, headers={"Content-Type": "application/json"})
    assert response.status_code in {400, 422}, response.text[:200]
    assert len(response.content) < SMALL_ANSWER_BYTES


def _scope(content_type: bytes = b"application/json") -> dict:
    return {"type": "http", "method": "POST", "path": "/", "headers": [(b"content-type", content_type)]}


def test_checked_body_is_handed_on_unchanged_and_then_the_connection():
    incoming = [
        {"type": "http.request", "body": b'{"a":', "more_body": True},
        {"type": "http.request", "body": b" 1}", "more_body": False},
        {"type": "http.disconnect"},
    ]
    seen = []

    async def inner(scope, receive, send):
        seen.extend([await receive(), await receive()])

    async def receive():
        return incoming.pop(0)

    async def send(message):
        raise AssertionError("a good body gets no answer from the check")

    asyncio.run(StrictJsonBodyMiddleware(inner)(_scope(), receive, send))
    assert seen == [
        {"type": "http.request", "body": b'{"a": 1}', "more_body": False},
        {"type": "http.disconnect"},
    ]


def test_client_that_leaves_mid_body_is_passed_on_as_a_disconnect():
    incoming = [{"type": "http.request", "body": b'{"a": NaN', "more_body": True}, {"type": "http.disconnect"}]
    seen = []

    async def inner(scope, receive, send):
        seen.append(await receive())

    async def receive():
        return incoming.pop(0)

    async def send(message):
        raise AssertionError("no answer to a client that left")

    asyncio.run(StrictJsonBodyMiddleware(inner)(_scope(), receive, send))
    assert seen == [{"type": "http.disconnect"}]


def test_other_connection_types_pass_through():
    seen = []

    async def inner(scope, receive, send):
        seen.append(scope["type"])

    asyncio.run(StrictJsonBodyMiddleware(inner)({"type": "lifespan"}, None, None))
    assert seen == ["lifespan"]

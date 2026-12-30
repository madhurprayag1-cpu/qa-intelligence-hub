import asyncio
import json
import subprocess

import httpx
import pytest

from app.core.ai_provider import MockAIProvider
from delivery.intake import parse_issue
from delivery.provider import (
    BoundedPatchProvider,
    MeteredOpenAIProvider,
    ProviderBudget,
    ProviderRejected,
    read_git_sources,
)
from delivery.orchestrator import ExecutionBudget

# Synthetic header marker only; no private key material.
SYNTHETIC_PEM_HEADER = "".join(("-" * 5, "BEGIN", " ", "PRIVATE", " ", "KEY", "-" * 5))

REPO = "owner/repo"
PATH = "frontend/src/demo.tsx"
TEST = "tests/unit/test_demo.py"


@pytest.fixture
def requirement(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    path = tmp_path / PATH
    path.parent.mkdir(parents=True)
    path.write_text("export const demo = 1;\n")
    subprocess.run(["git", "-C", str(tmp_path), "add", PATH], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(tmp_path),
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "-qm",
            "fixture",
        ],
        check=True,
    )
    sha = subprocess.check_output(["git", "-C", str(tmp_path), "rev-parse", "HEAD"], text=True).strip()
    payload = {
        "repository": {"full_name": REPO},
        "sender": {"login": "owner"},
        "issue": {
            "number": 18,
            "state": "open",
            "user": {"login": "owner"},
            "body": "### Problem statement\nDemo old value\n### Proposed behavior\nUse 2\n### Testable acceptance criteria\n- Demo is 2\n### Risks and dependencies\nNone.",
        },
    }
    return parse_issue(
        payload, repository=REPO, trusted_owner="owner", base_sha=sha, approved_paths=(PATH, TEST)
    ), tmp_path


def budget(**kwargs):
    args = dict(
        provider_name="openai",
        model="test-model",
        max_input_bytes=8192,
        max_input_tokens=4096,
        max_output_tokens=256,
        max_total_tokens=4352,
        max_patch_bytes=8192,
        timeout_seconds=10,
        max_cost_microusd=100_000,
        input_rate_microusd_per_million=100_000,
        output_rate_microusd_per_million=200_000,
    )
    args.update(kwargs)
    return ProviderBudget(**args)


def response(content=None, **kwargs):
    data = {
        "model": "test-model",
        "status": "completed",
        "service_tier": "default",
        "output": [
            {
                "type": "message",
                "role": "assistant",
                "status": "completed",
                "content": [
                    {
                        "type": "output_text",
                        "text": content or json.dumps({"files": [{"path": PATH, "content": "export const demo = 2;"}]}),
                    }
                ],
            }
        ],
        "usage": {"input_tokens": 100, "output_tokens": 40, "total_tokens": 140},
    }
    data.update(kwargs)
    return data


def adapter(requirement, handler, **kwargs):
    req, root = requirement
    auth = kwargs.pop("auth", budget())
    count_handler = kwargs.pop(
        "count_handler", lambda _: httpx.Response(200, json={"object": "response.input_tokens", "input_tokens": 100})
    )

    def route(request):
        if request.url.path == "/v1/responses/input_tokens":
            return count_handler(request)
        return handler(request)

    provider = MeteredOpenAIProvider(
        model=auth.model,
        api_key="fixture-only",
        output_token_cap=128,
        deadline_seconds=5,
        transport=httpx.MockTransport(route),
    )
    client = BoundedPatchProvider(
        provider=provider,
        repository_root=root,
        authorization=auth,
        **kwargs,
    )
    return req, client


def test_reads_verified_base_not_dirty_worktree_and_new_file_is_absent(requirement):
    req, root = requirement
    (root / PATH).write_text("uncommitted secret")
    sources = read_git_sources(root, req, max_bytes=8192)
    assert sources[0].content == "export const demo = 1;\n"
    assert sources[0].blob_sha
    assert sources[1].content is None and sources[1].blob_sha is None


def test_transport_is_single_attempt_fixed_endpoint_and_measured_usage(requirement):
    calls = []
    counts = []

    def count(request):
        counts.append(json.loads(request.content))
        assert str(request.url) == "https://api.openai.com/v1/responses/input_tokens"
        assert "max_output_tokens" not in counts[0] and "store" not in counts[0]
        return httpx.Response(200, json={"object": "response.input_tokens", "input_tokens": 100})

    def handle(request):
        calls.append(request)
        assert str(request.url) == "https://api.openai.com/v1/responses"
        body = json.loads(request.content)
        assert body["max_output_tokens"] == 128 and body["model"] == "test-model"
        assert "export const demo = 1" in body["input"]
        assert "fixture-only" not in body["input"]
        assert body["store"] is False and body["service_tier"] == "default"
        assert counts == [{key: body[key] for key in ("model", "instructions", "input")}]
        return httpx.Response(200, json=response())

    req, client = adapter(requirement, handle, count_handler=count)
    p = client(req, budget=ExecutionBudget(max_patch_bytes=8192, timeout_seconds=10))
    assert p.files[0].path == PATH and p.files[0].content.endswith("2;")
    assert client.last_usage.input_tokens == 100 and client.last_usage.output_tokens == 40
    assert client.last_usage.estimated_cost_microusd == 18
    with pytest.raises(ProviderRejected):
        client(req, budget=ExecutionBudget(max_patch_bytes=8192, timeout_seconds=10))
    assert len(calls) == 1 and len(counts) == 1


@pytest.mark.parametrize(
    "body",
    [
        response(usage=None),
        response(status="incomplete", incomplete_details={"reason": "max_output_tokens"}),
        response(usage={"input_tokens": 100, "output_tokens": 129, "total_tokens": 229}),
        response(usage={"input_tokens": 101, "output_tokens": 40, "total_tokens": 141}),
        response(service_tier="priority"),
        response(content='{"files":[{"path":"AGENTS.md","content":"x"}]}'),
        response(content='{"files":[{"path":"frontend/src/demo.tsx","content":"x","extra":true}]}'),
        response(content='{"files":[],"files":[{"path":"frontend/src/demo.tsx","content":"x"}]}'),
        response(content=json.dumps({"files": [{"path": "frontend/src/demo.tsx", "content": SYNTHETIC_PEM_HEADER}]})),
        response(model="different"),
    ],
)
def test_invalid_model_output_cannot_become_patch(requirement, body):
    req, client = adapter(requirement, lambda _: httpx.Response(200, json=body))
    with pytest.raises(ProviderRejected):
        client(req, budget=ExecutionBudget(max_patch_bytes=8192, timeout_seconds=10))


def test_budget_preflight_blocks_without_invocation(requirement):
    def fail(_):
        pytest.fail("Budget-rejected request reached network")

    req, client = adapter(requirement, fail, auth=budget(max_cost_microusd=1))
    with pytest.raises(ProviderRejected):
        client(req, budget=ExecutionBudget(max_patch_bytes=8192, timeout_seconds=10))
    assert client.last_usage is None


def test_rejects_mock_or_unmetered_provider_before_generate(requirement):
    req, root = requirement
    provider = MockAIProvider()
    with pytest.raises(ProviderRejected):
        BoundedPatchProvider(
            provider=provider, repository_root=root, authorization=budget(), count_input_tokens=lambda *_: 10
        )


def test_redirect_and_429_do_not_retry(requirement):
    for status in (302, 429):
        calls = []

        def handle(request):
            calls.append(request)
            return httpx.Response(status, headers={"Location": "https://attacker.invalid/"})

        req, client = adapter(requirement, handle)
        with pytest.raises(ProviderRejected):
            client(req, budget=ExecutionBudget(max_patch_bytes=8192, timeout_seconds=10))
        assert len(calls) == 1


def test_concrete_transport_requires_explicit_network_opt_in():
    with pytest.raises(ProviderRejected):
        MeteredOpenAIProvider(model="test-model", api_key="fixture-only", output_token_cap=128, deadline_seconds=5)


def test_direct_generate_without_budget_permit_is_blocked():
    def fail(_):
        pytest.fail("Direct invocation without approved budget reached network")

    provider = MeteredOpenAIProvider(
        model="test-model",
        api_key="fixture-only",
        output_token_cap=128,
        deadline_seconds=5,
        transport=httpx.MockTransport(fail),
    )
    with pytest.raises(ProviderRejected):
        asyncio.run(provider.generate("unapproved", system="test"))


def test_secret_like_source_is_rejected_before_transmission(requirement):
    from dataclasses import replace

    req, root = requirement
    key = SYNTHETIC_PEM_HEADER
    (root / PATH).write_text(key)
    subprocess.run(["git", "-C", str(root), "add", PATH], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(root),
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "-qm",
            "fixture secret marker",
        ],
        check=True,
    )
    sha = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip()

    def fail(_):
        pytest.fail("Secret-like source reached network")

    _, client = adapter(requirement, fail)
    with pytest.raises(ProviderRejected) as exc:
        client(replace(req, base_sha=sha), budget=ExecutionBudget(max_patch_bytes=8192, timeout_seconds=10))
    assert key not in str(exc.value)
    assert not client.invoked


def test_malformed_or_large_count_blocks_before_generation(requirement):
    for counted in (
        {"object": "wrong", "input_tokens": 100},
        {"object": "response.input_tokens", "input_tokens": 5000},
        {"object": "response.input_tokens", "input_tokens": True},
    ):

        def fail(_):
            pytest.fail("Invalid count reached generation")

        req, client = adapter(requirement, fail, count_handler=lambda _: httpx.Response(200, json=counted))
        with pytest.raises(ProviderRejected):
            client(req, budget=ExecutionBudget(max_patch_bytes=8192, timeout_seconds=10))
        assert not client.invoked


def test_confirmed_count_endpoint_failure_never_retries_or_generates(requirement):
    calls = []

    def fail_count(request):
        calls.append(str(request.url))
        return httpx.Response(429)

    def fail(_):
        pytest.fail("Count failure reached generation")

    req, client = adapter(requirement, fail, count_handler=fail_count)
    with pytest.raises(ProviderRejected):
        client(req, budget=ExecutionBudget(max_patch_bytes=8192, timeout_seconds=10))
    assert calls == ["https://api.openai.com/v1/responses/input_tokens"]
    assert not client.invoked

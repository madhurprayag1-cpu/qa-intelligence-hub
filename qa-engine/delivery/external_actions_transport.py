"""Read-only GitHub Actions transport for an owner-dispatched task consumer.

Uses the runner's short-lived contents/issues/actions read token; no publisher
or execution credentials. Only fixed repository GET endpoints are accepted.
Artifact transfer drops Authorization before following a single storage URL.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import json
import re
import urllib.error
import urllib.parse
import urllib.request

from autonomous.owner_receipts import OWNER_ID, OWNER_LOGIN, REPOSITORY_ID
from delivery.github_app import REPOSITORY
from delivery.intake import valid_sha

_ROOT = f"repos/{REPOSITORY}"
_PROVENANCE_PATH = ".github/workflows/external-task-verify.yml"
_NUM = r"[1-9][0-9]{0,19}"
_ROUTES = re.compile(
    re.escape(_ROOT)
    + rf"(?:|/git/ref/heads/main|/issues/{_NUM}|/actions/runs/{_NUM}"
    + r"(?:/attempts/1/jobs\?per_page=100&page=1|/artifacts\?per_page=100&page=1)?"
    + rf"|/branches\?per_page=100&page={_NUM})"
)
_MAX_RESPONSE = 8_000_000
_MAX_ARCHIVE = 128_000
_STORAGE = re.compile(r"[a-z0-9-]+\.blob\.core\.windows\.net")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate native JSON field")
        result[key] = value
    return result


def _reject_constant(_value):
    raise ValueError("Nonfinite native JSON value")


class ActionsReadTransport:
    """Use only the protected caller's real read token; no fixture fallback."""

    def __init__(self, token: str):
        if not isinstance(token, str) or not token or any(c.isspace() for c in token):
            raise ValueError("Missing native read credential")
        self._token = token
        # Disable inherited HTTP(S) proxy settings, ambient auth and redirects.
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())

    def _api_request(self, endpoint: str):
        return urllib.request.Request(
            "https://api.github.com/" + endpoint,
            method="GET",
            headers={
                "Authorization": "Bearer " + self._token,
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "qa-hub-external-task-reader",
            },
        )

    @staticmethod
    def _read(response, maximum: int) -> bytes:
        if response.status != 200:
            raise ValueError("Unverified native response status")
        size = response.headers.get("Content-Length")
        if size is not None and (not size.isdecimal() or int(size) > maximum):
            raise ValueError("Native response too large")
        data = response.read(maximum + 1)
        if len(data) > maximum:
            raise ValueError("Native response too large")
        if size is not None and len(data) != int(size):
            raise ValueError("Incomplete native response")
        return data

    def get(self, endpoint: str, *, max_bytes: int) -> dict | list:
        if not isinstance(endpoint, str) or not _ROUTES.fullmatch(endpoint):
            raise ValueError("Unapproved native read endpoint")
        if type(max_bytes) is not int or not 0 < max_bytes <= _MAX_RESPONSE:
            raise ValueError("Invalid native response byte limit")
        try:
            with self._opener.open(self._api_request(endpoint), timeout=20) as response:
                data = self._read(response, max_bytes)
                next_page = 'rel="next"' in response.headers.get("Link", "")
            parsed = json.loads(data, object_pairs_hook=_unique_pairs, parse_constant=_reject_constant)
            if not isinstance(parsed, (dict, list)):
                raise ValueError("Unexpected native JSON type")
            if next_page and ("/branches?" not in endpoint or not isinstance(parsed, list) or len(parsed) != 100):
                raise ValueError("Incomplete native pagination")
            return parsed
        except (OSError, ValueError, UnicodeError, OverflowError) as error:
            if isinstance(error, urllib.error.HTTPError):
                error.close()
            raise ValueError("Native read failed") from None

    def download_archive(self, artifact_id: int, *, max_bytes: int) -> bytes:
        if type(artifact_id) is not int or not 0 < artifact_id < 10**20:
            raise ValueError("Invalid native artifact ID")
        if type(max_bytes) is not int or not 0 < max_bytes <= _MAX_ARCHIVE:
            raise ValueError("Invalid native artifact byte limit")
        try:
            try:
                with self._opener.open(
                    self._api_request(f"{_ROOT}/actions/artifacts/{artifact_id}/zip"), timeout=20
                ) as response:
                    return self._read(response, max_bytes)
            except urllib.error.HTTPError as redirect:
                location = redirect.headers.get("Location")
                status = redirect.code
                redirect.close()
                if status != 302 or not isinstance(location, str) or len(location) > 8192:
                    raise ValueError("Unverified artifact redirect")
            parsed = urllib.parse.urlsplit(location)
            if (
                parsed.scheme != "https"
                or parsed.hostname is None
                or not _STORAGE.fullmatch(parsed.hostname)
                or parsed.port not in (None, 443)
                or parsed.username is not None
                or parsed.password is not None
                or parsed.fragment
                or not parsed.path.startswith("/")
                or not parsed.query
                or any(ord(c) < 32 for c in location)
            ):
                raise ValueError("Unapproved artifact storage URL")
            # Construct a new GET with no bearer token or cookie. Never
            # follow further redirects (including storage redirects).
            request = urllib.request.Request(location, method="GET")
            with self._opener.open(request, timeout=20) as response:
                return self._read(response, max_bytes)
        except (OSError, ValueError, UnicodeError, OverflowError) as error:
            if isinstance(error, urllib.error.HTTPError):
                error.close()
            raise ValueError("Native artifact download failed") from None


def _owner(value) -> bool:
    return (
        isinstance(value, dict)
        and type(value.get("id")) is int
        and value["id"] == OWNER_ID
        and value.get("login") == OWNER_LOGIN
        and value.get("type") == "User"
    )


def _repo(value) -> bool:
    return (
        isinstance(value, dict)
        and type(value.get("id")) is int
        and value["id"] == REPOSITORY_ID
        and value.get("full_name") == REPOSITORY
    )


def verify_controller_run(run: dict, *, run_id: int, trusted_base: str, now: datetime) -> bool:
    """Validate exact native current owner-dispatched consumer attempt."""
    try:
        created = datetime.fromisoformat(run["created_at"].replace("Z", "+00:00"))
        return (
            type(run_id) is int
            and run_id > 0
            and type(run["id"]) is int
            and run["id"] == run_id
            and type(run["run_attempt"]) is int
            and run["run_attempt"] == 1
            and run["event"] == "workflow_dispatch"
            and run["status"] == "in_progress"
            and run["conclusion"] is None
            and run["path"] == _PROVENANCE_PATH
            and run["head_branch"] == "main"
            and valid_sha(trusted_base)
            and run["head_sha"] == trusted_base
            and _repo(run["repository"])
            and _repo(run["head_repository"])
            and _owner(run["actor"])
            and _owner(run["triggering_actor"])
            and now.tzinfo is not None
            and now - timedelta(hours=1) <= created <= now.astimezone(UTC)
        )
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return False

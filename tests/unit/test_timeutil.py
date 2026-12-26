"""app.core.timeutil: one "now" and naive/aware-proof UTC helpers (roadmap P2-7)."""

from datetime import datetime, timedelta, timezone

import pytest
from pydantic import BaseModel

from app.core.timeutil import (
    UTC,
    NaiveUtcDateTime,
    as_naive_utc,
    isoformat_utc,
    isoformat_utc_z,
    to_aware,
    utc_now,
)
from app.db.database import SESSION_TIME_ZONE, transaction_settings, transaction_timeouts

NAIVE = datetime(2026, 3, 4, 5, 6, 7, 123456)
AWARE_UTC = NAIVE.replace(tzinfo=UTC)
# The same instant written with another offset, as a timestamptz column read in a
# non-UTC session (or a client) would return it.
AWARE_IST = AWARE_UTC.astimezone(timezone(timedelta(hours=5, minutes=30)))
AWARE_NY = AWARE_UTC.astimezone(timezone(timedelta(hours=-5)))


def test_utc_now_is_aware_utc_and_current():
    before = datetime.now(timezone.utc)
    now = utc_now()
    after = datetime.now(timezone.utc)
    assert now.tzinfo is not None and now.utcoffset() == timedelta(0)
    assert before <= now <= after


@pytest.mark.parametrize("value", [NAIVE, AWARE_UTC, AWARE_IST, AWARE_NY])
def test_every_form_of_one_instant_normalises_to_the_same_values(value):
    assert to_aware(value) == AWARE_UTC
    assert to_aware(value).utcoffset() == timedelta(0)
    assert as_naive_utc(value) == NAIVE
    assert as_naive_utc(value).tzinfo is None


@pytest.mark.parametrize("value", [NAIVE, AWARE_UTC, AWARE_IST, AWARE_NY])
def test_isoformat_is_the_api_text_of_today_for_naive_and_aware_values(value):
    # What the API sent for a naive column value: datetime.isoformat(), no offset.
    assert isoformat_utc(value) == NAIVE.isoformat() == "2026-03-04T05:06:07.123456"
    assert isoformat_utc_z(value) == "2026-03-04T05:06:07.123456Z"


def test_isoformat_keeps_whole_seconds_without_a_fraction():
    whole = datetime(2026, 10, 15, 9, 0)
    assert isoformat_utc(whole) == "2026-10-15T09:00:00"
    assert isoformat_utc(whole.replace(tzinfo=UTC)) == "2026-10-15T09:00:00"


def test_none_passes_through():
    assert to_aware(None) is None
    assert as_naive_utc(None) is None


def test_mixed_values_compare_and_subtract_once_normalised():
    later_naive = NAIVE + timedelta(minutes=1)
    with pytest.raises(TypeError):
        _ = later_naive > AWARE_IST  # the bug the helpers exist for
    assert to_aware(later_naive) > to_aware(AWARE_IST)
    assert to_aware(later_naive) - to_aware(AWARE_IST) == timedelta(minutes=1)
    assert sorted([to_aware(later_naive), to_aware(AWARE_NY)]) == [AWARE_UTC, AWARE_UTC + timedelta(minutes=1)]


def test_day_boundary_uses_the_utc_date():
    # 23:30 in New York on 3 March is 04:30 UTC on 4 March.
    evening_ny = datetime(2026, 3, 3, 23, 30, tzinfo=timezone(timedelta(hours=-5)))
    assert as_naive_utc(evening_ny) == datetime(2026, 3, 4, 4, 30)


class _Row(BaseModel):
    at: NaiveUtcDateTime


@pytest.mark.parametrize("value", [NAIVE, AWARE_UTC, AWARE_IST])
def test_naive_utc_field_serialises_like_a_naive_datetime(value):
    row = _Row(at=value)
    assert row.model_dump_json() == '{"at":"2026-03-04T05:06:07.123456"}'
    # A plain datetime field would have sent "...Z" for the aware value.


def test_naive_utc_field_does_not_claim_the_date_time_format():
    # OpenAPI's ``date-time`` format is RFC 3339, which requires an offset; this text has none.
    for mode in ("validation", "serialization"):
        assert _Row.model_json_schema(mode=mode)["properties"]["at"] == {
            "description": "UTC, ISO 8601, sent without an offset.",
            "title": "At",
            "type": "string",
        }


def test_app_transactions_pin_the_session_time_zone_to_utc():
    url = "postgresql+psycopg://qa@localhost:5432/qa"
    assert SESSION_TIME_ZONE == "UTC"
    assert transaction_settings(url) == {**transaction_timeouts(url), "TimeZone": "UTC"}
    assert transaction_settings("sqlite:///x.db") == {}

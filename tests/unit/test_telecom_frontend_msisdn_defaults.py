"""The Telecom form's pre-filled MSISDNs must pass the API's own E.164 check.

The form shipped "+1-555-010-0042" as its default. Subscriber.validate_msisdn
accepts only "+" followed by digits, so "Provision" with the default values
answered 422. This test reads the defaults from the component source and runs
them through the real validator, so the two cannot drift apart again.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from pydantic import ValidationError

from domains.telecom.factories import PlanFactory
from domains.telecom.models import SIMCard, Subscriber

ROOT = Path(__file__).resolve().parents[2]
TELECOM_VIEW = ROOT / "frontend" / "src" / "components" / "TelecomView.tsx"
# useState defaults of the provisioning and SIM-swap MSISDN fields.
_MSISDN_DEFAULT = re.compile(r'const \[(msisdn|swapMsisdn), set\w+\] = useState\("([^"]*)"\)')


def _subscriber(msisdn: str) -> Subscriber:
    return Subscriber(
        subscriber_id="SUB-TEST",
        msisdn=msisdn,
        sim=SIMCard(iccid="89014103211118510720", imsi="310410123456789"),
        plan=PlanFactory.PLANS[0],
    )


def _form_defaults() -> dict[str, str]:
    found = dict(_MSISDN_DEFAULT.findall(TELECOM_VIEW.read_text(encoding="utf-8")))
    assert set(found) == {"msisdn", "swapMsisdn"}, f"MSISDN defaults not found in {TELECOM_VIEW}: {found}"
    return found


@pytest.mark.parametrize("field", ["msisdn", "swapMsisdn"])
def test_form_default_msisdn_passes_api_validator(field: str) -> None:
    value = _form_defaults()[field]
    assert _subscriber(value).msisdn == value


def test_hyphenated_msisdn_is_still_rejected() -> None:
    # Guards the premise: the old default really is refused by the API model.
    with pytest.raises(ValidationError, match="E.164"):
        _subscriber("+1-555-010-0042")

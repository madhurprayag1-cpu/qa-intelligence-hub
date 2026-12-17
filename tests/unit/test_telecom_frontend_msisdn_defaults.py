"""The Telecom form's pre-filled identifiers must pass the API's own validators.

History:
- The form shipped "+1-555-010-0042" as its default. Subscriber.validate_msisdn
  accepts only "+" followed by digits, so "Provision" with the defaults answered 422.
- The fix "+15550100042" was one fixed number. msisdn, iccid and imsi are each
  UNIQUE in telecom_subscribers, so the next user's default Provision answered 409.

The form now draws its identifiers per form instance (TelecomView.tsx,
syntheticTelecomLine) from these formats. TelecomView.test.tsx checks that every
generated value matches the same patterns; this test checks that the patterns'
extreme values pass the real API validators, so the two cannot drift apart.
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

# Same patterns as TelecomView.test.tsx ("fictionalMsisdn", "testIccid", "testImsi").
FICTIONAL_MSISDN = re.compile(r"^\+1[2-9][0-8]\d55501\d\d$")
TEST_ICCID = re.compile(r"^8900101\d{13}$")
TEST_IMSI = re.compile(r"^00101\d{10}$")

# Lowest and highest value of each format (area codes 200..989, lines 0100..0199).
MSISDN_BOUNDS = ["+12005550100", "+19895550199"]
ICCID_BOUNDS = ["8900101" + "0" * 13, "8900101" + "9" * 13]
IMSI_BOUNDS = ["00101" + "0" * 10, "00101" + "9" * 10]


def _subscriber(msisdn: str, iccid: str = ICCID_BOUNDS[0], imsi: str = IMSI_BOUNDS[0]) -> Subscriber:
    return Subscriber(
        subscriber_id="SUB-TEST",
        msisdn=msisdn,
        sim=SIMCard(iccid=iccid, imsi=imsi),
        plan=PlanFactory.PLANS[0],
    )


@pytest.mark.parametrize("msisdn", MSISDN_BOUNDS)
def test_generated_msisdn_format_passes_api_validator(msisdn: str) -> None:
    assert FICTIONAL_MSISDN.match(msisdn)
    assert _subscriber(msisdn).msisdn == msisdn


@pytest.mark.parametrize(("iccid", "imsi"), list(zip(ICCID_BOUNDS, IMSI_BOUNDS, strict=True)))
def test_generated_sim_format_passes_api_validator(iccid: str, imsi: str) -> None:
    assert TEST_ICCID.match(iccid)
    assert TEST_IMSI.match(imsi)
    sim = _subscriber(MSISDN_BOUNDS[0], iccid=iccid, imsi=imsi).sim
    assert (sim.iccid, sim.imsi) == (iccid, imsi)


_IDENTIFIER_STATE = re.compile(
    r"const \[(msisdn|iccid|imsi|swapMsisdn|swapNewIccid|swapNewImsi), set\w+\] = useState\(([^)]*)\)"
)


def test_form_has_no_fixed_identifier_default() -> None:
    # A literal default (useState("+1...") / useState("8901...")) is shared by every
    # user and collides on the UNIQUE columns; the defaults must come from the generator.
    source = TELECOM_VIEW.read_text(encoding="utf-8")
    found = dict(_IDENTIFIER_STATE.findall(source))
    assert set(found) == {"msisdn", "iccid", "imsi", "swapMsisdn", "swapNewIccid", "swapNewImsi"}, found
    fixed = {field: init for field, init in found.items() if not init.startswith("defaults.")}
    assert fixed == {}, f"fixed identifier defaults in {TELECOM_VIEW}: {fixed}"
    for prefix in ("55501", "8900101", "00101"):
        assert prefix in source, f"generator format {prefix!r} not found in {TELECOM_VIEW}"


def test_hyphenated_msisdn_is_still_rejected() -> None:
    # Guards the premise of the first fix: the old default really is refused by the API model.
    with pytest.raises(ValidationError, match="E.164"):
        _subscriber("+1-555-010-0042")

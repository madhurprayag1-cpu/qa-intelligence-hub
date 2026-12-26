"""The telecom form offers exactly the status changes that the API's state machine accepts."""

import re
from pathlib import Path

from domains.telecom.models import SubscriptionStateMachine

VIEW = Path(__file__).resolve().parents[2] / "frontend" / "src" / "components" / "TelecomView.tsx"


def _offered_by_the_form() -> dict[str, set[str]]:
    source = VIEW.read_text(encoding="utf-8")
    block = re.search(r"const NEXT_SUBSCRIPTION_STATUSES[^{]*\{(.*?)\n\};", source, re.DOTALL)
    assert block, "NEXT_SUBSCRIPTION_STATUSES not found in TelecomView.tsx"
    rows = re.findall(r"^\s*(\w+): \[(.*?)\],$", block.group(1), re.MULTILINE)
    return {status: set(re.findall(r'"(\w+)"', following)) for status, following in rows}


def test_form_offers_the_transitions_of_the_state_machine():
    accepted = {
        status.value: {following.value for following in allowed}
        for status, allowed in SubscriptionStateMachine.ALLOWED_TRANSITIONS.items()
    }
    assert _offered_by_the_form() == accepted

"""Response models for the FinTech router routes that had none (roadmap P2-11).

They describe exactly what the routes return today, key for key and in the
same order. Keys that only one branch of a route returns are optional and,
with ``response_model_exclude_unset=True``, absent (not null) when the route
does not send them.
"""
from typing import Dict, Optional

from pydantic import BaseModel, Field


class FinTechTransaction(BaseModel):
    """One row of GET /fintech/transactions/{account_id}, newest first."""

    transaction_id: str
    source_account_id: str
    destination_account_id: str
    amount: float
    currency: str
    description: Optional[str]
    status: str
    created_at: str = Field(description="ISO 8601 time the transfer settled (UTC, no offset); empty if unknown.")


class FinTechTransferReceipt(BaseModel):
    """POST /fintech/transfers.

    ``simulated_defect`` and ``persisted`` are sent only by the DEF-FT-001
    (DOUBLE_DEBIT_RACE) simulation, which stores nothing (``persisted: false``).
    """

    transaction_id: str
    timestamp: str
    source_account_id: str
    destination_account_id: str
    amount: float
    currency: str
    source_new_balance: float
    dest_new_balance: float
    status: str
    simulated_defect: Optional[str] = None
    persisted: Optional[bool] = None


class FinTechSwiftReceipt(BaseModel):
    """POST /fintech/transfers/swift: acknowledgement of an ISO 20022 pain.001 message."""

    message_id: str
    instruction_id: str
    status: str
    iso_standard: str
    amount: float
    currency: str
    timestamp: str


class FinTechDefectSummary(BaseModel):
    """One scenario in GET /fintech/defects."""

    id: str
    code: str
    name: str
    category: str
    affected_endpoint: str
    description: str
    how_to_reproduce: str
    expected_qa_detection: str
    headers: Dict[str, str]

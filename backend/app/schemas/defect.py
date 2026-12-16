"""Response models for the defect catalogues (GET /defects, GET /healthcare/defects)."""

from typing import Dict

from pydantic import BaseModel


class DefectSummary(BaseModel):
    """Documentation of one intentionally engineered defect scenario."""

    id: str
    name: str
    category: str
    affected_endpoint: str
    description: str
    how_to_reproduce: str
    expected_qa_detection: str
    headers: Dict[str, str]

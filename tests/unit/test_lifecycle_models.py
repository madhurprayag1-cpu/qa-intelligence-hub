from app.models.lifecycle import (
    ProductionIncidentModel,
    ProductionObservationModel,
    RequirementTraceModel,
)


def test_lifecycle_table_schema_contains_revision_binding():
    assert RequirementTraceModel.__table__.c.source_sha is not None
    assert ProductionObservationModel.__table__.c.serving_sha is not None
    assert ProductionIncidentModel.__table__.c.source_sha is not None

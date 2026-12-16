"""Compatibility re-export: airline defects moved to ``app.domains.airline.defects``.

Roadmap P3-6. New code imports from the airline domain module; this module
keeps every existing ``from app.core.defects import ...`` working.
"""

from app.domains.airline.defects import (
    DEFECT_REGISTRY,
    DefectDefinition,
    DefectType,
    get_active_defect,
)

__all__ = ["DEFECT_REGISTRY", "DefectDefinition", "DefectType", "get_active_defect"]

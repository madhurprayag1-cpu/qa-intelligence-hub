"""Opt-in for synthetic fixtures only. No native release authority."""

import inspect
import json
from pathlib import Path

from db_constraint_reference import PROPERTY, SOURCE, observe


def record_seat_boundary(request, db, *, operation, seats, capacity, error=None):
    observation = observe(
        dialect=db.bind.dialect.name,
        operation=operation,
        seats=seats,
        capacity=capacity,
        error=error,
    )
    if observation is not None:
        frame = inspect.currentframe()
        caller = frame.f_back if frame else None
        try:
            if caller is None:
                raise ValueError("missing native call source")
            path = Path(caller.f_code.co_filename).resolve().relative_to(request.config.rootpath).as_posix()
            if path != SOURCE:
                raise ValueError("unexpected native call source")
            record = {
                "nodeid": request.node.nodeid,
                "source": {"path": path, "line": caller.f_lineno},
                "observation": observation,
            }
        finally:
            del frame, caller
        request.node.user_properties.append((PROPERTY, json.dumps(record, sort_keys=True, separators=(",", ":"))))

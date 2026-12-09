import logging
from typing import Annotated

from fastapi import Depends, Query, Response
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.integrations.ml_client import MLClient, get_ml_client
from app.services import alert_service

log = logging.getLogger(__name__)

DB = Annotated[Session, Depends(get_db)]
ML = Annotated[MLClient, Depends(get_ml_client)]
Limit = Annotated[int, Query(ge=1, le=500)]
Offset = Annotated[int, Query(ge=0)]


def set_total(response: Response, total: int) -> None:
    """Total row count for paginated lists (the body stays a plain JSON array)."""
    response.headers["X-Total-Count"] = str(total)


def refresh_alerts(db: Session) -> None:
    """Re-evaluate rule-based alerts after a state change. Alerts are derived data: a failure here
    must not undo the (already committed) business operation, so it is logged, not raised."""
    try:
        alert_service.evaluate_rules(db)
    except Exception:  # pragma: no cover - defensive
        db.rollback()
        log.exception("Alert rule evaluation failed")

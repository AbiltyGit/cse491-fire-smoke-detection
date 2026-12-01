from pathlib import Path
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.models import DetectionEvent, NotificationLog, UserDevice
from app.schemas import FcmStatusOut, NotificationDispatchOut, NotificationLogOut
from app.services.fcm_service import (
    ANDROID_CHANNEL_ID,
    dispatch_event_notifications,
    get_fcm_mode,
)

router = APIRouter(prefix="/notifications", tags=["notifications"])


@router.get("/status", response_model=FcmStatusOut)
def get_fcm_status(db: Session = Depends(get_db)):
    """Report active FCM mode (live_fcm or dry_run), credential availability, and devices."""
    device_count = db.scalar(select(func.count()).select_from(UserDevice)) or 0
    return FcmStatusOut(
        mode=get_fcm_mode(),
        credentials_path=settings.fcm_credentials_path,
        credentials_present=Path(settings.fcm_credentials_path).is_file(),
        registered_devices=device_count,
        android_channel_id=ANDROID_CHANNEL_ID,
    )


@router.get("", response_model=list[NotificationLogOut])
def list_notifications(
    event_id: uuid.UUID | None = None,
    device_id: uuid.UUID | None = None,
    status_filter: str | None = Query(
        None,
        alias="status",
        pattern="^(sent|delivered|failed|acknowledged)$",
    ),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    """List notification dispatch logs with optional event, device, and status filters."""
    q = select(NotificationLog).order_by(NotificationLog.sent_at.desc())
    if event_id is not None:
        q = q.where(NotificationLog.event_id == event_id)
    if device_id is not None:
        q = q.where(NotificationLog.device_id == device_id)
    if status_filter is not None:
        q = q.where(NotificationLog.status == status_filter)
    return db.scalars(q.limit(limit).offset(offset)).all()


@router.post("/test/{event_id}", response_model=NotificationDispatchOut)
def test_dispatch_for_event(event_id: uuid.UUID, db: Session = Depends(get_db)):
    """Manually trigger FCM dispatch (or dry-run simulation) for an existing event."""
    event = db.get(DetectionEvent, event_id)
    if event is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Event not found")
    mode, payload, logs = dispatch_event_notifications(db, event)
    return NotificationDispatchOut(
        event_id=event.id,
        mode=mode,
        dispatched_count=len(logs),
        payload_preview=payload,
        logs=logs,
    )

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.models import Camera, DetectionBox, DetectionEvent, NotificationLog
from app.schemas import EventCreate, EventOut
from app.services.fcm_service import dispatch_event_notifications
from app.services.snapshot import resolve_snapshot_url, save_base64_snapshot

router = APIRouter(prefix="/events", tags=["events"])


def serialize_event(event: DetectionEvent, request: Request) -> EventOut:
    """Serialize DetectionEvent with a caller-reachable snapshot_path URL."""
    out = EventOut.model_validate(event)
    return out.model_copy(
        update={"snapshot_path": resolve_snapshot_url(out.snapshot_path, request)}
    )


@router.post("", response_model=EventOut, status_code=status.HTTP_201_CREATED)
def create_event(body: EventCreate, request: Request, db: Session = Depends(get_db)):
    if db.get(Camera, body.camera_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Camera not found")

    snapshot_path = body.snapshot_path
    if snapshot_path is None and body.snapshot_base64:
        try:
            _, snapshot_path = save_base64_snapshot(
                snapshot_base64=body.snapshot_base64,
                snapshots_dir=settings.snapshots_dir,
                public_base_url=settings.public_base_url,
            )
        except ValueError as exc:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc

    classes = {b.class_name for b in body.boxes}
    event = DetectionEvent(
        camera_id=body.camera_id,
        event_type="both" if len(classes) > 1 else classes.pop(),
        max_confidence=max(b.confidence for b in body.boxes),
        frame_streak=body.frame_streak,
        snapshot_path=snapshot_path,
        boxes=[DetectionBox(**b.model_dump()) for b in body.boxes],
    )
    db.add(event)
    db.commit()
    db.refresh(event)
    dispatch_event_notifications(db, event)
    return serialize_event(event, request)


@router.get("", response_model=list[EventOut])
def list_events(
    request: Request,
    camera_id: uuid.UUID | None = None,
    event_type: str | None = Query(None, pattern="^(flame|smoke|both)$"),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    q = select(DetectionEvent).order_by(DetectionEvent.detected_at.desc())
    if camera_id:
        q = q.where(DetectionEvent.camera_id == camera_id)
    if event_type:
        q = q.where(DetectionEvent.event_type == event_type)
    events = db.scalars(q.limit(limit).offset(offset)).all()
    return [serialize_event(ev, request) for ev in events]


@router.get("/{event_id}", response_model=EventOut)
def get_event(event_id: uuid.UUID, request: Request, db: Session = Depends(get_db)):
    event = db.get(DetectionEvent, event_id)
    if event is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Event not found")
    return serialize_event(event, request)


@router.post("/{event_id}/acknowledge", response_model=EventOut)
def acknowledge_event(
    event_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
):
    """Mark a detection event and its notification logs as acknowledged."""
    event = db.get(DetectionEvent, event_id)
    if event is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Event not found")

    now = datetime.now(timezone.utc)
    if event.acknowledged_at is None:
        event.acknowledged_at = now

    logs = db.scalars(
        select(NotificationLog).where(
            NotificationLog.event_id == event.id,
            NotificationLog.status != "acknowledged",
        )
    ).all()
    for log in logs:
        log.status = "acknowledged"
        log.acknowledged_at = now

    db.commit()
    db.refresh(event)
    return serialize_event(event, request)

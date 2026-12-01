import logging
from pathlib import Path
import threading
import time
from typing import Literal
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models import DetectionEvent, NotificationLog, UserDevice

logger = logging.getLogger(__name__)

ANDROID_CHANNEL_ID = "pyroguard_fire_alerts"

_init_lock = threading.Lock()
_firebase_ready = False


def _ensure_firebase_initialized() -> bool:
    """Initialize firebase_admin once if the service-account file exists on disk."""
    global _firebase_ready
    if _firebase_ready:
        return True

    cred_path = Path(settings.fcm_credentials_path)
    if not cred_path.is_file():
        return False

    with _init_lock:
        if _firebase_ready:
            return True
        try:
            import firebase_admin
            from firebase_admin import credentials

            if not firebase_admin._apps:
                firebase_admin.initialize_app(credentials.Certificate(str(cred_path)))
            _firebase_ready = True
            return True
        except Exception as exc:
            logger.warning("Failed to initialize Firebase Admin SDK: %s", exc)
            return False


def get_fcm_mode() -> Literal["live_fcm", "dry_run"]:
    """Return 'live_fcm' when Firebase Admin credentials are active, else 'dry_run'."""
    return "live_fcm" if _ensure_firebase_initialized() else "dry_run"


def build_fcm_payload(event: DetectionEvent) -> dict:
    """Build the mobile-aligned FCM notification payload for a confirmed event."""
    if event.event_type == "both":
        title = "🔥 FLAME & SMOKE DETECTED"
    elif event.event_type == "flame":
        title = "🔥 FLAME DETECTED"
    else:
        title = "💨 SMOKE DETECTED"

    cam_parts = [p for p in (event.camera_name, event.camera_location) if p]
    cam_label = " · ".join(cam_parts) if cam_parts else f"Camera {str(event.camera_id)[:8]}"
    conf_pct = int(round(event.max_confidence * 100))
    body = f"{cam_label} ({conf_pct}% conf, {event.frame_streak}-frame streak)"

    return {
        "notification": {
            "title": title,
            "body": body,
        },
        "data": {
            "event_id": str(event.id),
            "camera_id": str(event.camera_id),
            "event_type": event.event_type,
            "max_confidence": f"{event.max_confidence:.2f}",
            "frame_streak": str(event.frame_streak),
            "snapshot_path": event.snapshot_path or "",
        },
        "android": {
            "priority": "high",
            "notification": {
                "channel_id": ANDROID_CHANNEL_ID,
            },
        },
    }


def dispatch_event_notifications(
    db: Session,
    event: DetectionEvent,
) -> tuple[Literal["live_fcm", "dry_run"], dict, list[NotificationLog]]:
    """Dispatch FCM push alerts (or dry-run logs) to all registered mobile devices."""
    payload = build_fcm_payload(event)
    devices = db.scalars(select(UserDevice).order_by(UserDevice.registered_at.desc())).all()
    mode = get_fcm_mode()
    if not devices:
        return mode, payload, []

    logs: list[NotificationLog] = []
    for device in devices:
        t0 = time.perf_counter()
        if mode == "live_fcm":
            try:
                from firebase_admin import messaging

                message = messaging.Message(
                    token=device.fcm_token,
                    notification=messaging.Notification(
                        title=payload["notification"]["title"],
                        body=payload["notification"]["body"],
                    ),
                    data=payload["data"],
                    android=messaging.AndroidConfig(
                        priority="high",
                        notification=messaging.AndroidNotification(
                            channel_id=ANDROID_CHANNEL_ID,
                        ),
                    ),
                )
                msg_id = messaging.send(message)
                msg_status = "sent"
            except Exception as exc:
                logger.warning("FCM send failed for device %s: %s", device.id, exc)
                msg_id = f"error:{type(exc).__name__}"
                msg_status = "failed"
        else:
            msg_id = f"dry-run-{uuid.uuid4().hex[:12]}"
            msg_status = "sent"

        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        log = NotificationLog(
            event_id=event.id,
            device_id=device.id,
            fcm_message_id=msg_id,
            status=msg_status,
            latency_ms=latency_ms,
        )
        db.add(log)
        logs.append(log)

    db.commit()
    for log in logs:
        db.refresh(log)
    db.refresh(event)
    return mode, payload, logs

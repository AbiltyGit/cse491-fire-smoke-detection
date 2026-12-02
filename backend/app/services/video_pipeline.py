from dataclasses import dataclass
from datetime import datetime, timezone
import logging
import threading
import time
import uuid

import cv2
from fastapi import HTTPException, status
import numpy as np
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import SessionLocal
from app.models import Camera, DetectionBox, DetectionEvent
from app.services.detector_adapter import (
    DetectedBox,
    build_demo_sequence,
    get_default_detector,
)
from app.services.fcm_service import dispatch_event_notifications
from app.services.snapshot import annotate_and_save_snapshot
from app.services.temporal_filter import TemporalVerificationFilter

logger = logging.getLogger(__name__)


def persist_confirmed_event(
    db: Session,
    camera: Camera,
    boxes: list[DetectedBox],
    frame_streak: int,
    frame: np.ndarray,
) -> DetectionEvent:
    """Save an annotated snapshot and persist a confirmed DetectionEvent + boxes."""
    _, snapshot_url = annotate_and_save_snapshot(
        frame=frame,
        boxes=boxes,
        camera_name=camera.name,
        frame_streak=frame_streak,
        snapshots_dir=settings.snapshots_dir,
        public_base_url=settings.public_base_url,
    )
    classes = {b.class_name for b in boxes}
    event = DetectionEvent(
        camera_id=camera.id,
        event_type="both" if len(classes) > 1 else classes.pop(),
        max_confidence=max(b.confidence for b in boxes),
        frame_streak=frame_streak,
        snapshot_path=snapshot_url,
        boxes=[
            DetectionBox(
                class_name=b.class_name,
                confidence=b.confidence,
                x_min=b.x_min,
                y_min=b.y_min,
                x_max=b.x_max,
                y_max=b.y_max,
            )
            for b in boxes
        ],
    )
    db.add(event)
    db.commit()
    db.refresh(event)
    dispatch_event_notifications(db, event)
    return event


def _evaluate_frame_step(
    db: Session,
    camera: Camera,
    temporal_filter: TemporalVerificationFilter,
    frame_index: int,
    scenario_label: str,
    frame: np.ndarray,
    detections: list[DetectedBox],
    now: float,
    prev_unconfirmed_positive: bool,
) -> tuple[dict, DetectionEvent | None, bool, bool]:
    """Evaluate one frame through the temporal filter and persist if confirmed."""
    decision = temporal_filter.update(bool(detections), now=now)
    burst_suppressed = prev_unconfirmed_positive and not detections
    next_unconfirmed_positive = bool(detections) and not decision.confirmed and not decision.suppressed_by_cooldown

    confirmed_event: DetectionEvent | None = None
    if decision.confirmed:
        confirmed_event = persist_confirmed_event(
            db=db,
            camera=camera,
            boxes=detections,
            frame_streak=decision.streak,
            frame=frame,
        )

    trace_entry = {
        "frame_index": frame_index,
        "scenario_label": scenario_label,
        "detected_classes": sorted({b.class_name for b in detections}),
        "max_confidence": max((b.confidence for b in detections), default=0.0),
        "streak": decision.streak,
        "confirmed": decision.confirmed,
        "suppressed_by_cooldown": decision.suppressed_by_cooldown,
        "event_id": confirmed_event.id if confirmed_event else None,
    }
    return trace_entry, confirmed_event, burst_suppressed, next_unconfirmed_positive


def run_demo_scenario(
    db: Session,
    camera: Camera,
    window_size: int,
    cooldown_seconds: float,
) -> dict:
    """Execute the 15-frame synthetic demo proving confounder suppression and confirmation."""
    temporal_filter = TemporalVerificationFilter(
        window_size=window_size,
        cooldown_seconds=cooldown_seconds,
    )
    trace: list[dict] = []
    confirmed_events: list[DetectionEvent] = []
    confounder_bursts_suppressed = 0
    cooldown_suppressed_frames = 0
    prev_unconfirmed = False

    sequence = build_demo_sequence()
    for i, step in enumerate(sequence):
        entry, event, burst_suppressed, prev_unconfirmed = _evaluate_frame_step(
            db=db,
            camera=camera,
            temporal_filter=temporal_filter,
            frame_index=step.frame_index,
            scenario_label=step.scenario_label,
            frame=step.frame,
            detections=step.detections,
            now=float(i) * 0.25,
            prev_unconfirmed_positive=prev_unconfirmed,
        )
        trace.append(entry)
        if burst_suppressed:
            confounder_bursts_suppressed += 1
        if entry["suppressed_by_cooldown"]:
            cooldown_suppressed_frames += 1
        if event is not None:
            confirmed_events.append(event)

    return {
        "camera_id": camera.id,
        "detector_mode": "demo_sequence",
        "window_size": window_size,
        "cooldown_seconds": cooldown_seconds,
        "frames_processed": len(sequence),
        "confounder_bursts_suppressed": confounder_bursts_suppressed,
        "cooldown_suppressed_frames": cooldown_suppressed_frames,
        "confirmed_events": confirmed_events,
        "trace": trace,
    }


def process_video_source(
    db: Session,
    camera: Camera,
    source_url: str,
    max_frames: int,
    sample_every_n: int,
    window_size: int,
    cooldown_seconds: float,
) -> dict:
    """Decode frames from an RTSP stream or video file with OpenCV and run detection."""
    cap = cv2.VideoCapture(source_url)
    if not cap.isOpened():
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Unable to open video source: {source_url}",
        )

    detector = get_default_detector(
        settings.yolo_weights_path,
        imgsz=settings.yolo_imgsz,
        iou_threshold=settings.yolo_iou_threshold,
    )
    temporal_filter = TemporalVerificationFilter(
        window_size=window_size,
        cooldown_seconds=cooldown_seconds,
    )
    trace: list[dict] = []
    confirmed_events: list[DetectionEvent] = []
    confounder_bursts_suppressed = 0
    cooldown_suppressed_frames = 0
    prev_unconfirmed = False
    frames_processed = 0
    raw_index = 0

    try:
        while frames_processed < max_frames:
            ok, frame = cap.read()
            if not ok or frame is None:
                break
            raw_index += 1
            if (raw_index - 1) % sample_every_n != 0:
                continue

            frames_processed += 1
            detections = detector.predict(frame, conf_threshold=camera.conf_threshold)
            entry, event, burst_suppressed, prev_unconfirmed = _evaluate_frame_step(
                db=db,
                camera=camera,
                temporal_filter=temporal_filter,
                frame_index=raw_index,
                scenario_label="video_frame",
                frame=frame,
                detections=detections,
                now=time.monotonic(),
                prev_unconfirmed_positive=prev_unconfirmed,
            )
            trace.append(entry)
            if burst_suppressed:
                confounder_bursts_suppressed += 1
            if entry["suppressed_by_cooldown"]:
                cooldown_suppressed_frames += 1
            if event is not None:
                confirmed_events.append(event)
    finally:
        cap.release()

    return {
        "camera_id": camera.id,
        "detector_mode": detector.mode,
        "window_size": window_size,
        "cooldown_seconds": cooldown_seconds,
        "frames_processed": frames_processed,
        "confounder_bursts_suppressed": confounder_bursts_suppressed,
        "cooldown_suppressed_frames": cooldown_suppressed_frames,
        "confirmed_events": confirmed_events,
        "trace": trace,
    }


@dataclass
class _StreamWorker:
    camera_id: uuid.UUID
    source_url: str
    started_at: datetime
    stop_event: threading.Event
    thread: threading.Thread
    frames_processed: int = 0
    events_confirmed: int = 0
    last_error: str | None = None


class StreamManager:
    """Manages background OpenCV RTSP ingestion worker threads per camera."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._workers: dict[uuid.UUID, _StreamWorker] = {}

    def start_stream(
        self,
        camera: Camera,
        source_url: str | None = None,
        window_size: int | None = None,
        cooldown_seconds: float | None = None,
    ) -> dict:
        target_url = source_url or camera.rtsp_url
        win = window_size if window_size is not None else settings.temporal_window_size
        cd = cooldown_seconds if cooldown_seconds is not None else settings.alert_cooldown_seconds

        with self._lock:
            existing = self._workers.get(camera.id)
            if existing is not None and existing.thread.is_alive():
                return self._serialize(existing)

            stop_event = threading.Event()
            worker = _StreamWorker(
                camera_id=camera.id,
                source_url=target_url,
                started_at=datetime.now(timezone.utc),
                stop_event=stop_event,
                thread=threading.Thread(
                    target=self._run_worker,
                    args=(camera.id, target_url, camera.conf_threshold, win, cd, stop_event),
                    name=f"rtsp-worker-{camera.id}",
                    daemon=True,
                ),
            )
            self._workers[camera.id] = worker
            worker.thread.start()
            return self._serialize(worker)

    def _run_worker(
        self,
        camera_id: uuid.UUID,
        source_url: str,
        conf_threshold: float,
        window_size: int,
        cooldown_seconds: float,
        stop_event: threading.Event,
    ) -> None:
        detector = get_default_detector(
        settings.yolo_weights_path,
        imgsz=settings.yolo_imgsz,
        iou_threshold=settings.yolo_iou_threshold,
    )
        temporal_filter = TemporalVerificationFilter(
            window_size=window_size,
            cooldown_seconds=cooldown_seconds,
        )
        cap = cv2.VideoCapture(source_url)
        if not cap.isOpened():
            with self._lock:
                if camera_id in self._workers:
                    self._workers[camera_id].last_error = f"Unable to open stream: {source_url}"
            return

        try:
            while not stop_event.is_set():
                ok, frame = cap.read()
                if not ok or frame is None:
                    time.sleep(0.25)
                    continue

                detections = detector.predict(frame, conf_threshold=conf_threshold)
                decision = temporal_filter.update(bool(detections))

                with self._lock:
                    worker = self._workers.get(camera_id)
                    if worker is not None:
                        worker.frames_processed += 1

                if decision.confirmed:
                    with SessionLocal() as db:
                        cam = db.get(Camera, camera_id)
                        if cam is not None:
                            persist_confirmed_event(db, cam, detections, decision.streak, frame)
                            with self._lock:
                                worker = self._workers.get(camera_id)
                                if worker is not None:
                                    worker.events_confirmed += 1
        except Exception as exc:
            logger.exception("RTSP stream worker failed for camera %s", camera_id)
            with self._lock:
                if camera_id in self._workers:
                    self._workers[camera_id].last_error = str(exc)
        finally:
            cap.release()

    def stop_stream(self, camera_id: uuid.UUID) -> bool:
        with self._lock:
            worker = self._workers.pop(camera_id, None)
        if worker is None:
            return False
        worker.stop_event.set()
        worker.thread.join(timeout=2.0)
        return True

    def stop_all(self) -> None:
        with self._lock:
            workers = list(self._workers.values())
            self._workers.clear()
        for worker in workers:
            worker.stop_event.set()
        for worker in workers:
            worker.thread.join(timeout=2.0)

    def list_streams(self) -> list[dict]:
        with self._lock:
            return [self._serialize(w) for w in self._workers.values()]

    @staticmethod
    def _serialize(worker: _StreamWorker) -> dict:
        return {
            "camera_id": worker.camera_id,
            "source_url": worker.source_url,
            "running": worker.thread.is_alive() and not worker.stop_event.is_set(),
            "started_at": worker.started_at,
            "frames_processed": worker.frames_processed,
            "events_confirmed": worker.events_confirmed,
            "last_error": worker.last_error,
        }


stream_manager = StreamManager()

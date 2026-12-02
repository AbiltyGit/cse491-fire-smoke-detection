from pathlib import Path
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.api.events import serialize_event
from app.core.config import settings
from app.core.database import get_db
from app.models import Camera
from app.schemas import (
    DemoRunRequest,
    PipelineRunSummary,
    PipelineStatusOut,
    SampleVideoOut,
    StreamStartRequest,
    StreamStatusItem,
    VideoProcessRequest,
)
from app.services.detector_adapter import get_default_detector
from app.services.video_pipeline import (
    process_video_source,
    run_demo_scenario,
    stream_manager,
)

router = APIRouter(prefix="/pipeline", tags=["pipeline"])

_VIDEO_EXTENSIONS = {".mp4", ".avi", ".mov", ".mkv"}


def _get_camera_or_404(db: Session, camera_id: uuid.UUID) -> Camera:
    camera = db.get(Camera, camera_id)
    if camera is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Camera not found")
    return camera


@router.get("/status", response_model=PipelineStatusOut)
def get_pipeline_status():
    """Return active detector mode, filter defaults, and running RTSP stream workers."""
    detector = get_default_detector(
        settings.yolo_weights_path,
        imgsz=settings.yolo_imgsz,
        iou_threshold=settings.yolo_iou_threshold,
    )
    return PipelineStatusOut(
        detector_mode=detector.mode,
        weights_path=settings.yolo_weights_path,
        weights_available=Path(settings.yolo_weights_path).is_file(),
        temporal_window_size=settings.temporal_window_size,
        alert_cooldown_seconds=settings.alert_cooldown_seconds,
        snapshots_dir=settings.snapshots_dir,
        active_streams=stream_manager.list_streams(),
    )


@router.get("/samples", response_model=list[SampleVideoOut])
def list_sample_videos():
    """List mounted sample videos available for testing via /pipeline/process-video."""
    samples_root = Path(settings.samples_dir)
    if not samples_root.is_dir():
        return []
    return [
        SampleVideoOut(
            filename=p.name,
            container_path=str(p),
            size_bytes=p.stat().st_size,
        )
        for p in sorted(samples_root.iterdir())
        if p.is_file() and p.suffix.lower() in _VIDEO_EXTENSIONS
    ]


@router.post("/run-demo", response_model=PipelineRunSummary)
def trigger_demo_pipeline(
    body: DemoRunRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    """Run a 15-frame synthetic scenario proving confounder suppression and confirmation."""
    camera = _get_camera_or_404(db, body.camera_id)
    summary = run_demo_scenario(
        db=db,
        camera=camera,
        window_size=body.window_size,
        cooldown_seconds=body.cooldown_seconds,
    )
    summary["confirmed_events"] = [
        serialize_event(ev, request) for ev in summary["confirmed_events"]
    ]
    return summary


@router.post("/process-video", response_model=PipelineRunSummary)
def process_video_endpoint(
    body: VideoProcessRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    """Decode frames from a camera RTSP URL or local MP4 path and run temporal verification."""
    camera = _get_camera_or_404(db, body.camera_id)
    source_url = body.source_url or camera.rtsp_url
    summary = process_video_source(
        db=db,
        camera=camera,
        source_url=source_url,
        max_frames=body.max_frames,
        sample_every_n=body.sample_every_n,
        window_size=body.window_size,
        cooldown_seconds=body.cooldown_seconds,
    )
    summary["confirmed_events"] = [
        serialize_event(ev, request) for ev in summary["confirmed_events"]
    ]
    return summary


@router.post(
    "/streams/{camera_id}/start",
    response_model=StreamStatusItem,
    status_code=status.HTTP_201_CREATED,
)
def start_camera_stream(
    camera_id: uuid.UUID,
    body: StreamStartRequest | None = None,
    db: Session = Depends(get_db),
):
    """Start a background OpenCV RTSP ingestion worker for the given camera."""
    camera = _get_camera_or_404(db, camera_id)
    req = body or StreamStartRequest()
    return stream_manager.start_stream(
        camera=camera,
        source_url=req.source_url,
        window_size=req.window_size,
        cooldown_seconds=req.cooldown_seconds,
    )


@router.post("/streams/{camera_id}/stop")
def stop_camera_stream(camera_id: uuid.UUID):
    """Stop a running background OpenCV RTSP ingestion worker."""
    stopped = stream_manager.stop_stream(camera_id)
    if not stopped:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No active stream for camera")
    return {"camera_id": str(camera_id), "stopped": True}

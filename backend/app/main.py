import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from app.api import cameras, devices, events, notifications, pipeline, users
from app.core.config import settings
from app.core.database import engine
from app.services.video_pipeline import stream_manager

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Prepare snapshot storage, apply idempotent schema checks, and clean up workers."""
    Path(settings.snapshots_dir).mkdir(parents=True, exist_ok=True)
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "ALTER TABLE detection_events "
                    "ADD COLUMN IF NOT EXISTS acknowledged_at TIMESTAMPTZ"
                )
            )
            conn.execute(
                text(
                    "ALTER TABLE notification_logs "
                    "ADD COLUMN IF NOT EXISTS latency_ms DOUBLE PRECISION"
                )
            )
    except Exception as exc:
        logger.warning("Startup schema check skipped or failed: %s", exc)
    yield
    stream_manager.stop_all()


app = FastAPI(
    title="CSE 491 Fire & Smoke Detection API",
    version="0.5.0",
    description="Backend service for camera management, video pipeline, detection logging, and FCM alert dispatch.",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)
Path(settings.snapshots_dir).mkdir(parents=True, exist_ok=True)
app.mount("/snapshots", StaticFiles(directory=settings.snapshots_dir, check_dir=False), name="snapshots")
app.include_router(cameras.router)
app.include_router(events.router)
app.include_router(users.router)
app.include_router(devices.router)
app.include_router(pipeline.router)
app.include_router(notifications.router)


@app.get("/health", tags=["system"])
def health_check():
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return {"status": "ok", "database": "up"}
    except Exception:
        return {"status": "degraded", "database": "down"}

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from app.api import cameras, devices, events, users
from app.core.database import engine

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Apply idempotent schema upgrades for existing database volumes on startup."""
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "ALTER TABLE detection_events "
                    "ADD COLUMN IF NOT EXISTS acknowledged_at TIMESTAMPTZ"
                )
            )
    except Exception as exc:
        logger.warning("Startup schema check skipped or failed: %s", exc)
    yield


app = FastAPI(
    title="CSE 491 Fire & Smoke Detection API",
    version="0.3.0",
    description="Backend service for camera management, detection logging, and FCM alert dispatch.",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(cameras.router)
app.include_router(events.router)
app.include_router(users.router)
app.include_router(devices.router)


@app.get("/health", tags=["system"])
def health_check():
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return {"status": "ok", "database": "up"}
    except Exception:
        return {"status": "degraded", "database": "down"}

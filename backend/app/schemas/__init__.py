import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class CameraBase(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    rtsp_url: str
    location: str | None = None
    conf_threshold: float = Field(0.45, ge=0, le=1)
    is_active: bool = True


class CameraCreate(CameraBase):
    pass


class CameraUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=120)
    rtsp_url: str | None = None
    location: str | None = None
    conf_threshold: float | None = Field(None, ge=0, le=1)
    is_active: bool | None = None


class CameraOut(CameraBase):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    created_at: datetime


class BoxIn(BaseModel):
    class_name: Literal["flame", "smoke"]
    confidence: float = Field(ge=0, le=1)
    x_min: float
    y_min: float
    x_max: float
    y_max: float


class BoxOut(BoxIn):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID


class EventCreate(BaseModel):
    camera_id: uuid.UUID
    frame_streak: int = Field(ge=1)
    snapshot_path: str | None = None
    snapshot_base64: str | None = None
    boxes: list[BoxIn] = Field(min_length=1)


class UserCreate(BaseModel):
    full_name: str = Field(min_length=1, max_length=120)
    email: str = Field(
        min_length=3,
        max_length=255,
        pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$",
    )
    role: Literal["operator", "admin"] = "operator"


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    full_name: str
    email: str
    role: str
    created_at: datetime


class DeviceRegisterIn(BaseModel):
    fcm_token: str = Field(min_length=1)
    platform: Literal["android", "ios"]
    user_id: uuid.UUID | None = None


class DeviceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    user_id: uuid.UUID
    fcm_token: str
    platform: str
    registered_at: datetime


class EventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    camera_id: uuid.UUID
    camera_name: str | None = None
    camera_location: str | None = None
    event_type: str
    max_confidence: float
    frame_streak: int
    snapshot_path: str | None
    acknowledged: bool = False
    acknowledged_at: datetime | None = None
    detected_at: datetime
    boxes: list[BoxOut]


class DemoRunRequest(BaseModel):
    camera_id: uuid.UUID
    window_size: int = Field(4, ge=1, le=10)
    cooldown_seconds: float = Field(30.0, ge=0.0, le=3600.0)


class VideoProcessRequest(BaseModel):
    camera_id: uuid.UUID
    source_url: str | None = None
    max_frames: int = Field(120, ge=1, le=3000)
    sample_every_n: int = Field(1, ge=1, le=60)
    window_size: int = Field(4, ge=1, le=10)
    cooldown_seconds: float = Field(30.0, ge=0.0, le=3600.0)


class StreamStartRequest(BaseModel):
    source_url: str | None = None
    window_size: int | None = Field(None, ge=1, le=10)
    cooldown_seconds: float | None = Field(None, ge=0.0, le=3600.0)


class FrameTraceItem(BaseModel):
    frame_index: int
    scenario_label: str
    detected_classes: list[str]
    max_confidence: float
    streak: int
    confirmed: bool
    suppressed_by_cooldown: bool
    event_id: uuid.UUID | None = None


class PipelineRunSummary(BaseModel):
    camera_id: uuid.UUID
    detector_mode: str
    window_size: int
    cooldown_seconds: float
    frames_processed: int
    confounder_bursts_suppressed: int
    cooldown_suppressed_frames: int
    confirmed_events: list[EventOut]
    trace: list[FrameTraceItem]


class StreamStatusItem(BaseModel):
    camera_id: uuid.UUID
    source_url: str
    running: bool
    started_at: datetime
    frames_processed: int
    events_confirmed: int
    last_error: str | None = None


class PipelineStatusOut(BaseModel):
    detector_mode: str
    weights_path: str
    weights_available: bool
    temporal_window_size: int
    alert_cooldown_seconds: float
    snapshots_dir: str
    active_streams: list[StreamStatusItem]


class NotificationLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    event_id: uuid.UUID
    device_id: uuid.UUID
    platform: str | None = None
    fcm_message_id: str | None
    status: str
    latency_ms: float | None = None
    is_dry_run: bool = False
    sent_at: datetime
    acknowledged_at: datetime | None = None


class FcmStatusOut(BaseModel):
    mode: Literal["live_fcm", "dry_run"]
    credentials_path: str
    credentials_present: bool
    registered_devices: int
    android_channel_id: str


class NotificationDispatchOut(BaseModel):
    event_id: uuid.UUID
    mode: Literal["live_fcm", "dry_run"]
    dispatched_count: int
    payload_preview: dict
    logs: list[NotificationLogOut]


class SampleVideoOut(BaseModel):
    filename: str
    container_path: str
    size_bytes: int

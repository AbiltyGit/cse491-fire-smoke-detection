"""Ultralytics YOLO inference wrapper for real-time flame and smoke detection."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import cv2
import numpy as np

ClassName = Literal["flame", "smoke"]

LABEL_MAP: dict[str, ClassName] = {
    "flame": "flame",
    "fire": "flame",
    "smoke": "smoke",
}

CLASS_COLORS: dict[ClassName, tuple[int, int, int]] = {
    "flame": (0, 69, 255),   # Orange-red (BGR)
    "smoke": (180, 180, 180),  # Light gray (BGR)
}


@dataclass(frozen=True)
class Detection:
    """Single bounding-box detection with both pixel and normalized [0, 1] coordinates."""

    class_name: ClassName
    confidence: float
    x_min: float
    y_min: float
    x_max: float
    y_max: float
    x1_px: int
    y1_px: int
    x2_px: int
    y2_px: int


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


class FireSmokeDetector:
    """Wrapper around Ultralytics YOLO weights for flame and smoke detection."""

    def __init__(
        self,
        weights_path: str | Path,
        conf_threshold: float = 0.45,
        iou_threshold: float = 0.45,
        imgsz: int = 640,
        device: str | int | None = None,
    ) -> None:
        from ultralytics import YOLO

        weights = Path(weights_path)
        if not weights.is_file():
            raise FileNotFoundError(f"YOLO weights not found: {weights}")

        self.weights_path = str(weights)
        self.conf_threshold = conf_threshold
        self.iou_threshold = iou_threshold
        self.imgsz = imgsz
        self.device = device
        self.model = YOLO(self.weights_path)

    def predict(
        self,
        frame: np.ndarray,
        conf_threshold: float | None = None,
    ) -> list[Detection]:
        """Run inference on a single BGR frame and return parsed detections."""
        height, width = frame.shape[:2]
        conf = self.conf_threshold if conf_threshold is None else conf_threshold

        results = self.model.predict(
            source=frame,
            conf=conf,
            iou=self.iou_threshold,
            imgsz=self.imgsz,
            device=self.device,
            verbose=False,
        )

        detections: list[Detection] = []
        for res in results:
            names = res.names or {}
            if res.boxes is None:
                continue
            for box in res.boxes:
                raw_label = str(names.get(int(box.cls[0]), "")).strip().lower()
                cls_name = LABEL_MAP.get(raw_label)
                if cls_name is None:
                    continue

                score = float(box.conf[0])
                x1, y1, x2, y2 = (float(v) for v in box.xyxy[0].tolist())
                detections.append(
                    Detection(
                        class_name=cls_name,
                        confidence=round(score, 4),
                        x_min=round(_clamp01(x1 / max(width, 1)), 4),
                        y_min=round(_clamp01(y1 / max(height, 1)), 4),
                        x_max=round(_clamp01(x2 / max(width, 1)), 4),
                        y_max=round(_clamp01(y2 / max(height, 1)), 4),
                        x1_px=max(0, int(round(x1))),
                        y1_px=max(0, int(round(y1))),
                        x2_px=min(width - 1, int(round(x2))),
                        y2_px=min(height - 1, int(round(y2))),
                    )
                )
        return detections

    @staticmethod
    def annotate_frame(
        frame: np.ndarray,
        detections: list[Detection],
        confirmed: bool = False,
        fps: float | None = None,
        status_text: str | None = None,
    ) -> np.ndarray:
        """Draw bounding boxes, labels, FPS, and temporal confirmation banner onto a frame."""
        canvas = frame.copy()
        for det in detections:
            color = CLASS_COLORS[det.class_name]
            cv2.rectangle(canvas, (det.x1_px, det.y1_px), (det.x2_px, det.y2_px), color, 2)
            label = f"{det.class_name.upper()} {det.confidence:.2f}"
            (tw, th), baseline = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.55, 2)
            y_top = max(th + baseline + 4, det.y1_px)
            cv2.rectangle(
                canvas,
                (det.x1_px, y_top - th - baseline - 4),
                (det.x1_px + tw + 6, y_top),
                color,
                -1,
            )
            cv2.putText(
                canvas,
                label,
                (det.x1_px + 3, y_top - baseline - 2),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.55,
                (255, 255, 255),
                2,
                cv2.LINE_AA,
            )

        # HUD header bar
        hud_color = (0, 0, 210) if confirmed else (35, 38, 45)
        cv2.rectangle(canvas, (0, 0), (canvas.shape[1], 36), hud_color, -1)
        hud_label = status_text or (
            "ALERT: CONFIRMED FIRE/SMOKE INCIDENT" if confirmed else "STATUS: MONITORING"
        )
        if fps is not None:
            hud_label = f"{hud_label}  |  {fps:.1f} FPS"
        cv2.putText(
            canvas,
            hud_label,
            (12, 24),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.6,
            (255, 255, 255),
            2,
            cv2.LINE_AA,
        )
        return canvas

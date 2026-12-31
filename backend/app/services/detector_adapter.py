from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

import cv2
import numpy as np


@dataclass(frozen=True)
class DetectedBox:
    """Normalized [0, 1] bounding-box detection produced by a detector backend."""

    class_name: Literal["flame", "smoke"]
    confidence: float
    x_min: float
    y_min: float
    x_max: float
    y_max: float


class DetectorAdapter(Protocol):
    """Model-independent detection interface consumed by the video pipeline."""

    mode: str

    def predict(self, frame: np.ndarray, conf_threshold: float = 0.45) -> list[DetectedBox]:
        """Run inference on one BGR frame and return normalized detections."""


@dataclass(frozen=True)
class DemoFrameStep:
    """One synthetic frame and its ground-truth/detector output for demo verification."""

    frame_index: int
    scenario_label: str
    frame: np.ndarray
    detections: list[DetectedBox]


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def _normalize_box(
    class_name: Literal["flame", "smoke"],
    confidence: float,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    width: int,
    height: int,
) -> DetectedBox:
    return DetectedBox(
        class_name=class_name,
        confidence=round(float(confidence), 4),
        x_min=round(_clamp01(x1 / max(width, 1)), 4),
        y_min=round(_clamp01(y1 / max(height, 1)), 4),
        x_max=round(_clamp01(x2 / max(width, 1)), 4),
        y_max=round(_clamp01(y2 / max(height, 1)), 4),
    )


class YoloDetectorAdapter:
    """Ultralytics YOLO inference adapter normalized to [0.0, 1.0] boxes."""

    mode = "yolo"

    def __init__(
        self,
        weights_path: str,
        imgsz: int = 512,
        iou_threshold: float = 0.45,
    ) -> None:
        from ultralytics import YOLO  # Lazy import so backend runs without ultralytics

        self._model = YOLO(weights_path)
        self._imgsz = imgsz
        self._iou_threshold = iou_threshold

    def predict(self, frame: np.ndarray, conf_threshold: float = 0.45) -> list[DetectedBox]:
        height, width = frame.shape[:2]
        results = self._model.predict(
            source=frame,
            conf=conf_threshold,
            iou=self._iou_threshold,
            imgsz=self._imgsz,
            verbose=False,
        )
        boxes: list[DetectedBox] = []
        for res in results:
            if res.boxes is None:
                continue
            names = res.names or {}
            for box in res.boxes:
                raw_label = str(names.get(int(box.cls[0]), "")).strip().lower()
                if raw_label in {"fire", "flame"}:
                    cls_name: Literal["flame", "smoke"] = "flame"
                elif raw_label == "smoke":
                    cls_name = "smoke"
                else:
                    continue
                conf = float(box.conf[0])
                x1, y1, x2, y2 = (float(v) for v in box.xyxy[0].tolist())
                boxes.append(_normalize_box(cls_name, conf, x1, y1, x2, y2, width, height))
        return boxes


class HeuristicFireSmokeDetector:
    """Pure OpenCV HSV contour heuristic used when YOLO weights are not yet mounted."""

    mode = "heuristic_opencv"

    def _find_regions(
        self,
        mask: np.ndarray,
        class_name: Literal["flame", "smoke"],
        width: int,
        height: int,
        min_area_ratio: float,
        base_conf: float,
    ) -> list[DetectedBox]:
        frame_area = float(max(width * height, 1))
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        boxes: list[DetectedBox] = []
        for cnt in contours:
            area = cv2.contourArea(cnt)
            ratio = area / frame_area
            if ratio < min_area_ratio:
                continue
            x, y, w, h = cv2.boundingRect(cnt)
            conf = min(0.96, base_conf + min(0.35, ratio * 2.5))
            boxes.append(_normalize_box(class_name, conf, x, y, x + w, y + h, width, height))
        return boxes

    def predict(self, frame: np.ndarray, conf_threshold: float = 0.45) -> list[DetectedBox]:
        height, width = frame.shape[:2]
        hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)

        # Warm high-saturation bright pixels (flame-like regions).
        flame_mask_low = cv2.inRange(hsv, np.array([0, 140, 180]), np.array([35, 255, 255]))
        flame_mask_high = cv2.inRange(hsv, np.array([165, 140, 180]), np.array([180, 255, 255]))
        flame_mask = cv2.bitwise_or(flame_mask_low, flame_mask_high)

        # Dense low-saturation mid-gray regions (smoke-like plumes).
        smoke_mask = cv2.inRange(hsv, np.array([0, 0, 110]), np.array([180, 45, 200]))

        candidates = (
            self._find_regions(flame_mask, "flame", width, height, 0.008, 0.62)
            + self._find_regions(smoke_mask, "smoke", width, height, 0.025, 0.55)
        )
        return [b for b in candidates if b.confidence >= conf_threshold]


def get_default_detector(
    weights_path: str | None = None,
    imgsz: int = 512,
    iou_threshold: float = 0.45,
) -> DetectorAdapter:
    """Return YOLO adapter when weights and ultralytics are available, else OpenCV heuristic."""
    if weights_path and Path(weights_path).is_file():
        try:
            return YoloDetectorAdapter(weights_path, imgsz=imgsz, iou_threshold=iou_threshold)
        except ImportError:
            pass
    return HeuristicFireSmokeDetector()


def _make_warehouse_backdrop(frame_index: int) -> np.ndarray:
    frame = np.full((360, 640, 3), (38, 42, 50), dtype=np.uint8)
    cv2.rectangle(frame, (0, 250), (640, 360), (54, 58, 66), -1)
    cv2.rectangle(frame, (40, 70), (180, 250), (62, 68, 78), 2)
    cv2.rectangle(frame, (450, 80), (600, 250), (62, 68, 78), 2)
    cv2.putText(
        frame,
        f"SIM-RTSP WAREHOUSE | FRAME {frame_index:02d}",
        (16, 342),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.55,
        (200, 205, 215),
        1,
        cv2.LINE_AA,
    )
    return frame


def build_demo_sequence() -> list[DemoFrameStep]:
    """Build a 15-frame synthetic scenario testing confounder suppression and confirmation."""
    steps: list[DemoFrameStep] = []
    for idx in range(1, 16):
        frame = _make_warehouse_backdrop(idx)
        detections: list[DetectedBox] = []

        if idx in (1, 2, 4, 5, 8):
            label = "normal_background"
        elif idx == 3:
            label = "confounder_single_frame_steam"
            cv2.ellipse(frame, (170, 180), (55, 35), 0, 0, 360, (190, 195, 200), -1)
            detections = [DetectedBox("smoke", 0.62, 0.18, 0.40, 0.36, 0.60)]
        elif idx in (6, 7):
            label = "confounder_two_frame_glare"
            cv2.circle(frame, (510, 115), 26, (90, 210, 255), -1)
            detections = [DetectedBox("flame", 0.58, 0.74, 0.24, 0.85, 0.40)]
        else:
            label = "sustained_fire_and_smoke"
            cv2.ellipse(frame, (310, 145), (90, 62), 0, 0, 360, (135, 140, 150), -1)
            cv2.ellipse(frame, (315, 225), (48, 65), 0, 0, 360, (25, 120, 255), -1)
            cv2.ellipse(frame, (315, 235), (26, 40), 0, 0, 360, (80, 225, 255), -1)
            detections = [
                DetectedBox("flame", 0.91, 0.41, 0.44, 0.57, 0.81),
                DetectedBox("smoke", 0.78, 0.34, 0.22, 0.63, 0.58),
            ]

        steps.append(DemoFrameStep(idx, label, frame, detections))
    return steps

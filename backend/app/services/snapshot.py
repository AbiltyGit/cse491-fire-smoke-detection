from datetime import datetime, timezone
from pathlib import Path
import uuid

import cv2
import numpy as np

from app.services.detector_adapter import DetectedBox

_CLASS_COLORS_BGR = {
    "flame": (40, 75, 255),   # Red-orange
    "smoke": (0, 185, 255),   # Amber
}


def annotate_and_save_snapshot(
    frame: np.ndarray,
    boxes: list[DetectedBox],
    camera_name: str,
    frame_streak: int,
    snapshots_dir: str,
    public_base_url: str,
) -> tuple[str, str]:
    """Draw normalized bounding boxes and metadata on a frame and persist as JPEG."""
    annotated = frame.copy()
    height, width = annotated.shape[:2]

    for box in boxes:
        x1 = max(0, min(width - 1, int(box.x_min * width)))
        y1 = max(0, min(height - 1, int(box.y_min * height)))
        x2 = max(0, min(width - 1, int(box.x_max * width)))
        y2 = max(0, min(height - 1, int(box.y_max * height)))
        color = _CLASS_COLORS_BGR.get(box.class_name, (0, 255, 0))

        cv2.rectangle(annotated, (x1, y1), (x2, y2), color, 2)
        label = f"{box.class_name.upper()} {int(round(box.confidence * 100))}%"
        (tw, th), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.55, 2)
        badge_top = max(0, y1 - th - 10)
        cv2.rectangle(annotated, (x1, badge_top), (x1 + tw + 10, badge_top + th + 10), color, -1)
        cv2.putText(
            annotated,
            label,
            (x1 + 5, badge_top + th + 4),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.55,
            (255, 255, 255),
            2,
            cv2.LINE_AA,
        )

    now = datetime.now(timezone.utc)
    cv2.rectangle(annotated, (0, 0), (width, 30), (20, 24, 30), -1)
    header = f"{camera_name} | streak={frame_streak} | {now.strftime('%Y-%m-%d %H:%M:%S UTC')}"
    cv2.putText(
        annotated,
        header,
        (10, 20),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.52,
        (240, 244, 248),
        1,
        cv2.LINE_AA,
    )

    out_dir = Path(snapshots_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{now.strftime('%Y%m%dT%H%M%SZ')}_{uuid.uuid4().hex[:8]}.jpg"
    file_path = out_dir / filename
    ok, encoded = cv2.imencode(".jpg", annotated, [int(cv2.IMWRITE_JPEG_QUALITY), 90])
    if not ok:
        raise RuntimeError("Failed to encode annotated snapshot as JPEG")
    file_path.write_bytes(encoded.tobytes())

    public_url = f"{public_base_url.rstrip('/')}/snapshots/{filename}"
    return str(file_path), public_url

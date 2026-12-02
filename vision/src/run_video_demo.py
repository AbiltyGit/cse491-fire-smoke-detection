"""Run YOLO + TemporalVerificationFilter on a video or build a test clip from test images."""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import time
from pathlib import Path

import cv2

SRC_DIR = Path(__file__).resolve().parent
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from detector import FireSmokeDetector  # noqa: E402
from temporal_filter import TemporalVerificationFilter  # noqa: E402

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}


def reencode_h264(src_mp4: Path) -> None:
    """Re-encode MP4 to H.264/yuv420p if ffmpeg is available (for WhatsApp/mobile playback)."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return
    tmp_out = src_mp4.with_suffix(".h264.mp4")
    cmd = [
        ffmpeg,
        "-y",
        "-i",
        str(src_mp4),
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(tmp_out),
    ]
    res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if res.returncode == 0 and tmp_out.is_file():
        tmp_out.replace(src_mp4)


def resize_letterbox(img, target_w: int = 640, target_h: int = 360):
    h, w = img.shape[:2]
    scale = min(target_w / w, target_h / h)
    nw, nh = int(w * scale), int(h * scale)
    resized = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA)
    canvas = cv2.copyMakeBorder(
        resized,
        top=(target_h - nh) // 2,
        bottom=target_h - nh - (target_h - nh) // 2,
        left=(target_w - nw) // 2,
        right=target_w - nw - (target_w - nw) // 2,
        borderType=cv2.BORDER_CONSTANT,
        value=(20, 22, 26),
    )
    return canvas


def build_test_clip_from_dataset(
    test_images_dir: Path,
    test_labels_dir: Path,
    output_mp4: Path,
    fps: int = 10,
) -> Path:
    """Create a realistic test video combining negative confounders and fire/smoke test scenes."""
    neg_paths: list[Path] = []
    pos_paths: list[Path] = []

    for img_path in sorted(test_images_dir.iterdir()):
        if not img_path.is_file() or img_path.suffix.lower() not in IMAGE_EXTS:
            continue
        lbl_path = test_labels_dir / f"{img_path.stem}.txt"
        content = lbl_path.read_text(encoding="utf-8").strip() if lbl_path.is_file() else ""
        if not content:
            neg_paths.append(img_path)
        else:
            # Prefer scenes with both flame (0) and smoke (1)
            lines = content.splitlines()
            has_flame = any(l.startswith("0 ") for l in lines)
            has_smoke = any(l.startswith("1 ") for l in lines)
            if has_flame and has_smoke:
                pos_paths.insert(0, img_path)
            else:
                pos_paths.append(img_path)

    if len(neg_paths) < 3 or len(pos_paths) < 5:
        raise RuntimeError("Not enough test images to build composite test clip.")

    # Sequence: 3 negative scenes (1.5s each) -> 5 fire/smoke scenes (1.5s each) -> 2 negative scenes (1s each)
    segments = (
        [(p, int(fps * 1.5)) for p in neg_paths[:3]]
        + [(p, int(fps * 1.5)) for p in pos_paths[:5]]
        + [(p, int(fps * 1.0)) for p in neg_paths[3:5]]
    )

    output_mp4.parent.mkdir(parents=True, exist_ok=True)
    writer = cv2.VideoWriter(
        str(output_mp4),
        cv2.VideoWriter_fourcc(*"mp4v"),
        fps,
        (640, 360),
    )
    for img_path, repeat_frames in segments:
        img = cv2.imread(str(img_path))
        if img is None:
            continue
        frame = resize_letterbox(img, 640, 360)
        for _ in range(repeat_frames):
            writer.write(frame)
    writer.release()
    reencode_h264(output_mp4)
    print(f"[demo] Built raw test clip: {output_mp4}")
    return output_mp4


def run_video_inference(
    input_mp4: Path,
    output_mp4: Path,
    weights_path: Path,
    conf: float = 0.45,
    window_size: int = 4,
    device: str = "0",
) -> dict:
    """Run FireSmokeDetector + TemporalVerificationFilter on an MP4 video."""
    cap = cv2.VideoCapture(str(input_mp4))
    if not cap.isOpened():
        raise RuntimeError(f"Failed to open video: {input_mp4}")

    fps_in = cap.get(cv2.CAP_PROP_FPS) or 15.0
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))

    output_mp4.parent.mkdir(parents=True, exist_ok=True)
    writer = cv2.VideoWriter(
        str(output_mp4),
        cv2.VideoWriter_fourcc(*"mp4v"),
        fps_in,
        (width, height),
    )

    detector = FireSmokeDetector(weights_path=weights_path, conf_threshold=conf, device=device)
    temporal = TemporalVerificationFilter(window_size=window_size)

    total_frames = 0
    positive_frames = 0
    confirmed_frames = 0
    t_total = 0.0

    while True:
        ok, frame = cap.read()
        if not ok:
            break
        t0 = time.perf_counter()
        detections = detector.predict(frame)
        has_det = len(detections) > 0
        confirmed = temporal.update(has_det)
        dt = time.perf_counter() - t0

        total_frames += 1
        t_total += dt
        if has_det:
            positive_frames += 1
        if confirmed:
            confirmed_frames += 1

        inst_fps = 1.0 / max(dt, 1e-6)
        annotated = detector.annotate_frame(
            frame=frame,
            detections=detections,
            confirmed=confirmed,
            fps=inst_fps,
        )
        writer.write(annotated)

    cap.release()
    writer.release()
    reencode_h264(output_mp4)

    avg_fps = total_frames / max(t_total, 1e-6)
    summary = {
        "input_video": str(input_mp4),
        "output_video": str(output_mp4),
        "total_frames": total_frames,
        "positive_frames": positive_frames,
        "confirmed_frames": confirmed_frames,
        "avg_inference_fps": round(avg_fps, 2),
    }
    print(f"[demo] Inference complete: {summary}")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Run YOLO fire/smoke video demo.")
    parser.add_argument("--weights", type=Path, default=Path("vision/weights/best.pt"))
    parser.add_argument("--input", type=Path, default=None, help="Input MP4 path.")
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("vision/samples/test_clip_annotated.mp4"),
        help="Output annotated MP4 path.",
    )
    parser.add_argument(
        "--build-test-clip",
        action="store_true",
        help="Build a raw test MP4 from datasets/fire_smoke test split before running inference.",
    )
    parser.add_argument(
        "--raw-clip-path",
        type=Path,
        default=Path("vision/samples/test_clip_raw.mp4"),
    )
    parser.add_argument("--conf", type=float, default=0.45)
    parser.add_argument("--window-size", type=int, default=4)
    parser.add_argument("--device", type=str, default="0")
    args = parser.parse_args()

    input_path = args.input
    if args.build_test_clip or input_path is None:
        input_path = build_test_clip_from_dataset(
            test_images_dir=Path("datasets/fire_smoke/images/test"),
            test_labels_dir=Path("datasets/fire_smoke/labels/test"),
            output_mp4=args.raw_clip_path,
        )

    run_video_inference(
        input_mp4=input_path,
        output_mp4=args.output,
        weights_path=args.weights,
        conf=args.conf,
        window_size=args.window_size,
        device=args.device,
    )


if __name__ == "__main__":
    main()

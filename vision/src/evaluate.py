"""Evaluate trained YOLO weights on accuracy metrics and real-time FPS."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import cv2
import torch

# Allow running directly as `python vision/src/evaluate.py`
SRC_DIR = Path(__file__).resolve().parent
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from detector import FireSmokeDetector  # noqa: E402
from temporal_filter import TemporalVerificationFilter  # noqa: E402
from train import resolve_data_yaml  # noqa: E402

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}


def benchmark_fps(
    weights_path: Path,
    image_dir: Path,
    num_frames: int = 200,
    warmup: int = 20,
    imgsz: int = 640,
    conf: float = 0.45,
    device: str = "0",
) -> dict:
    """Measure per-frame inference + temporal filter throughput in FPS and ms."""
    image_paths = sorted(
        p for p in image_dir.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTS
    )
    if not image_paths:
        raise RuntimeError(f"No images found in {image_dir} for FPS benchmark.")

    # Preload up to 64 frames into RAM so disk I/O doesn't skew GPU inference timing
    sample_frames = []
    for p in image_paths[: min(64, len(image_paths))]:
        img = cv2.imread(str(p))
        if img is not None:
            sample_frames.append(img)

    detector = FireSmokeDetector(
        weights_path=weights_path,
        conf_threshold=conf,
        imgsz=imgsz,
        device=device,
    )
    temporal_filter = TemporalVerificationFilter(window_size=4)

    for i in range(warmup):
        frame = sample_frames[i % len(sample_frames)]
        detector.predict(frame)

    if torch.cuda.is_available() and str(device) != "cpu":
        torch.cuda.synchronize()

    t_start = time.perf_counter()
    for i in range(num_frames):
        frame = sample_frames[i % len(sample_frames)]
        detections = detector.predict(frame)
        temporal_filter.update(bool(detections))

    if torch.cuda.is_available() and str(device) != "cpu":
        torch.cuda.synchronize()
    elapsed = time.perf_counter() - t_start

    avg_ms = (elapsed / num_frames) * 1000.0
    fps = num_frames / elapsed
    gpu_name = torch.cuda.get_device_name(0) if torch.cuda.is_available() and str(device) != "cpu" else "CPU"
    return {
        "device": gpu_name,
        "frames_benchmarked": num_frames,
        "imgsz": imgsz,
        "avg_latency_ms": round(avg_ms, 2),
        "fps": round(fps, 2),
        "meets_nfr1_15fps": fps >= 15.0,
        "meets_target_20fps": fps >= 20.0,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate baseline YOLO fire/smoke model.")
    parser.add_argument("--weights", type=Path, default=Path("vision/weights/best.pt"))
    parser.add_argument("--data", type=Path, default=Path("vision/configs/data.yaml"))
    parser.add_argument("--split", type=str, default="test", choices=["val", "test"])
    parser.add_argument("--imgsz", type=int, default=640)
    parser.add_argument("--batch", type=int, default=8)
    parser.add_argument("--device", type=str, default="0")
    parser.add_argument("--fps-frames", type=int, default=200)
    parser.add_argument("--output-dir", type=Path, default=Path("vision/reports"))
    args = parser.parse_args()

    from ultralytics import YOLO

    repo_root = Path.cwd()
    runtime_yaml = resolve_data_yaml(args.data.resolve(), repo_root)

    model = YOLO(str(args.weights))
    metrics = model.val(
        data=str(runtime_yaml),
        split=args.split,
        imgsz=args.imgsz,
        batch=args.batch,
        device=args.device,
        verbose=True,
    )

    precision = float(metrics.box.mp)
    recall = float(metrics.box.mr)
    map50 = float(metrics.box.map50)
    map50_95 = float(metrics.box.map)
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0

    per_class = {}
    names = metrics.names or {0: "flame", 1: "smoke"}
    for idx, cls_name in names.items():
        try:
            p_c, r_c, ap50_c, ap_c = metrics.box.class_result(idx)
            f1_c = (2 * p_c * r_c / (p_c + r_c)) if (p_c + r_c) > 0 else 0.0
            per_class[str(cls_name)] = {
                "precision": round(float(p_c), 4),
                "recall": round(float(r_c), 4),
                "f1_score": round(float(f1_c), 4),
                "map50": round(float(ap50_c), 4),
                "map50_95": round(float(ap_c), 4),
            }
        except Exception:
            pass

    image_dir = repo_root / "datasets" / "fire_smoke" / "images" / args.split
    fps_stats = benchmark_fps(
        weights_path=args.weights,
        image_dir=image_dir,
        num_frames=args.fps_frames,
        imgsz=args.imgsz,
        device=args.device,
    )

    report = {
        "weights": str(args.weights),
        "split": args.split,
        "overall": {
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1_score": round(f1, 4),
            "map50": round(map50, 4),
            "map50_95": round(map50_95, 4),
        },
        "per_class": per_class,
        "speed": fps_stats,
    }

    args.output_dir.mkdir(parents=True, exist_ok=True)
    json_path = args.output_dir / "baseline_metrics.json"
    json_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    md_lines = [
        "# Baseline YOLO Evaluation Report",
        "",
        f"- **Weights:** `{args.weights}`",
        f"- **Split:** `{args.split}`",
        f"- **Hardware:** `{fps_stats['device']}`",
        "",
        "## Accuracy Metrics",
        "",
        "| Class | Precision | Recall | F1-Score | mAP@50 | mAP@50-95 |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
        f"| **All** | {report['overall']['precision']:.4f} | {report['overall']['recall']:.4f} | {report['overall']['f1_score']:.4f} | {report['overall']['map50']:.4f} | {report['overall']['map50_95']:.4f} |",
    ]
    for cls_name, vals in per_class.items():
        md_lines.append(
            f"| {cls_name} | {vals['precision']:.4f} | {vals['recall']:.4f} | {vals['f1_score']:.4f} | {vals['map50']:.4f} | {vals['map50_95']:.4f} |"
        )
    md_lines.extend(
        [
            "",
            "## Inference Speed (NFR-1 Benchmark)",
            "",
            f"- **Average Latency:** `{fps_stats['avg_latency_ms']} ms/frame`",
            f"- **Throughput:** `{fps_stats['fps']} FPS` (NFR-1 >= 15 FPS: `{'PASS' if fps_stats['meets_nfr1_15fps'] else 'FAIL'}`, Target >= 20 FPS: `{'PASS' if fps_stats['meets_target_20fps'] else 'FAIL'}`)",
            "",
        ]
    )
    md_path = args.output_dir / "baseline_benchmark.md"
    md_path.write_text("\n".join(md_lines), encoding="utf-8")

    print("\n" + "\n".join(md_lines))
    print(f"[evaluate] Saved JSON report to {json_path}")
    print(f"[evaluate] Saved Markdown report to {md_path}")


if __name__ == "__main__":
    main()

"""Train a baseline YOLOv11/YOLOv8 flame and smoke detection model."""

from __future__ import annotations

import argparse
import shutil
from pathlib import Path

import yaml


def resolve_data_yaml(data_yaml: Path, repo_root: Path) -> Path:
    """Create a runtime copy of data.yaml with an absolute dataset path."""
    cfg = yaml.safe_load(data_yaml.read_text(encoding="utf-8"))
    raw_path = Path(cfg["path"])
    if not raw_path.is_absolute():
        # Resolve relative to repo root if ../datasets/... is used
        candidate = (data_yaml.parent / raw_path).resolve()
        if not candidate.exists():
            candidate = (repo_root / "datasets" / "fire_smoke").resolve()
        cfg["path"] = str(candidate)

    runtime_yaml = repo_root / "runs" / "runtime_data.yaml"
    runtime_yaml.parent.mkdir(parents=True, exist_ok=True)
    runtime_yaml.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    return runtime_yaml


def main() -> None:
    parser = argparse.ArgumentParser(description="Train baseline YOLO fire/smoke model.")
    parser.add_argument("--model", type=str, default="yolo11n.pt", help="Base YOLO weights.")
    parser.add_argument(
        "--data",
        type=Path,
        default=Path("vision/configs/data.yaml"),
        help="Path to YOLO data.yaml.",
    )
    parser.add_argument("--epochs", type=int, default=25)
    parser.add_argument("--imgsz", type=int, default=640)
    parser.add_argument("--batch", type=int, default=8)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--device", type=str, default="0")
    parser.add_argument("--patience", type=int, default=10)
    parser.add_argument("--project", type=Path, default=Path("runs/detect"))
    parser.add_argument("--name", type=str, default="baseline_yolo11n")
    parser.add_argument(
        "--export-weights",
        type=Path,
        default=Path("vision/weights/best.pt"),
        help="Destination path for the trained best.pt checkpoint.",
    )
    args = parser.parse_args()

    from ultralytics import YOLO

    repo_root = Path.cwd()
    runtime_yaml = resolve_data_yaml(args.data.resolve(), repo_root)

    model = YOLO(args.model)
    results = model.train(
        data=str(runtime_yaml),
        epochs=args.epochs,
        imgsz=args.imgsz,
        batch=args.batch,
        workers=args.workers,
        device=args.device,
        patience=args.patience,
        project=str(args.project),
        name=args.name,
        exist_ok=True,
        amp=True,
        hsv_h=0.015,
        hsv_s=0.7,
        hsv_v=0.4,
        fliplr=0.5,
        mosaic=1.0,
        scale=0.5,
        seed=42,
    )

    best_src = Path(results.save_dir) / "weights" / "best.pt"
    if best_src.is_file():
        args.export_weights.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(best_src, args.export_weights)
        print(f"[train] Exported best weights to {args.export_weights}")
    else:
        raise FileNotFoundError(f"Expected trained weights not found at {best_src}")


if __name__ == "__main__":
    main()

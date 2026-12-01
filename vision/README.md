# Vision Module — Real-Time Fire & Smoke Detection

Baseline computer vision pipeline for **CSE 491 — AI-Based Real-Time Fire and Smoke Detection and Early Warning System**.

## Structure

- `configs/data.yaml` — Ultralytics YOLO dataset config (`0: flame`, `1: smoke`).
- `src/prepare_dataset.py` — Extracts D-Fire dataset, remaps labels to `0: flame, 1: smoke`, preserves negative/confounder images, and builds stratified `train/val/test` splits.
- `src/train.py` — Trains a baseline `YOLOv11n` model and exports `vision/weights/best.pt`.
- `src/evaluate.py` — Computes `mAP@50`, `mAP@50-95`, `Precision`, `Recall`, `F1-Score`, and real-time GPU `FPS` / latency (NFR-1).
- `src/detector.py` — `FireSmokeDetector` inference wrapper + bounding-box/HUD annotation helper.
- `src/temporal_filter.py` — Sliding-window FIFO consecutive-frame confirmation filter (FR-3).
- `src/run_video_demo.py` — End-to-end video inference demo with temporal confirmation overlay.

## Quickstart

```bash
# 1. Create virtual environment (Python 3.12 + CUDA PyTorch)
cd vision
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python torch==2.6.0 torchvision==0.21.0 --index-url https://download.pytorch.org/whl/cu124
uv pip install --python .venv/bin/python -r requirements.txt pyyaml matplotlib
cd ..

# 2. Prepare D-Fire dataset (remaps classes & preserves negative confounders)
vision/.venv/bin/python vision/src/prepare_dataset.py \
  --zip-path datasets/dfire_yolo_20261016.zip \
  --max-train 3000 --max-val 600 --max-test 800 --neg-ratio 0.20

# 3. Train baseline YOLOv11n
vision/.venv/bin/python vision/src/train.py \
  --model yolo11n.pt --epochs 25 --imgsz 640 --batch 8

# 4. Evaluate accuracy & FPS
vision/.venv/bin/python vision/src/evaluate.py \
  --weights vision/weights/best.pt --split test

# 5. Run video demo with temporal filter
vision/.venv/bin/python vision/src/run_video_demo.py \
  --weights vision/weights/best.pt --build-test-clip
```

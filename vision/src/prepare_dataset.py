"""Prepare and preprocess the D-Fire dataset into Ultralytics YOLO format.

Maps D-Fire class IDs (0: smoke, 1: fire) to project class IDs (0: flame, 1: smoke)
defined in vision/configs/data.yaml, preserves negative confounder (background)
images, and optionally samples a stratified baseline subset for fast training.
"""

from __future__ import annotations

import argparse
import json
import random
import shutil
import zipfile
from collections import defaultdict
from pathlib import Path

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}

# D-Fire: 0 = smoke, 1 = fire  -->  Project data.yaml: 0 = flame, 1 = smoke
DFIRE_TO_PROJECT_CLASS = {
    0: 1,  # smoke -> 1 (smoke)
    1: 0,  # fire  -> 0 (flame)
}


def extract_archive(zip_path: Path, extract_dir: Path) -> Path:
    """Extract zip archive if not already extracted."""
    marker = extract_dir / ".extracted_ok"
    if marker.exists():
        print(f"[prepare] Using already extracted archive at {extract_dir}")
        return extract_dir

    extract_dir.mkdir(parents=True, exist_ok=True)
    print(f"[prepare] Extracting {zip_path} -> {extract_dir} ...")
    with zipfile.ZipFile(zip_path, "r") as zf:
        zf.extractall(extract_dir)
    marker.write_text("ok\n", encoding="utf-8")
    return extract_dir


def discover_split_dirs(root: Path) -> dict[str, tuple[Path, Path]]:
    """Auto-discover (images_dir, labels_dir) for train, val, and test splits."""
    splits: dict[str, tuple[Path, Path]] = {}
    aliases = {
        "train": ["train"],
        "val": ["val", "valid", "validation"],
        "test": ["test"],
    }

    # Search for either <split>/images + <split>/labels OR images/<split> + labels/<split>
    all_dirs = [root] + [p for p in root.rglob("*") if p.is_dir()]
    for canonical, names in aliases.items():
        for base in all_dirs:
            for name in names:
                cand1_img = base / name / "images"
                cand1_lbl = base / name / "labels"
                if cand1_img.is_dir() and cand1_lbl.is_dir():
                    splits[canonical] = (cand1_img, cand1_lbl)
                    break

                cand2_img = base / "images" / name
                cand2_lbl = base / "labels" / name
                if cand2_img.is_dir() and cand2_lbl.is_dir():
                    splits[canonical] = (cand2_img, cand2_lbl)
                    break
            if canonical in splits:
                break

    return splits


def remap_label_lines(label_path: Path) -> tuple[list[str], set[int]]:
    """Read a YOLO label file, remap class IDs, and return valid lines + present classes."""
    if not label_path.is_file():
        return [], set()

    remapped: list[str] = []
    classes: set[int] = set()
    for raw_line in label_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        parts = raw_line.strip().split()
        if len(parts) < 5:
            continue
        try:
            src_cls = int(float(parts[0]))
            coords = [float(x) for x in parts[1:5]]
        except ValueError:
            continue
        if src_cls not in DFIRE_TO_PROJECT_CLASS:
            continue
        # Validate normalized bbox bounds
        cx, cy, bw, bh = coords
        if bw <= 0 or bh <= 0 or cx < 0 or cx > 1 or cy < 0 or cy > 1:
            continue
        dst_cls = DFIRE_TO_PROJECT_CLASS[src_cls]
        classes.add(dst_cls)
        remapped.append(f"{dst_cls} {cx:.6f} {cy:.6f} {bw:.6f} {bh:.6f}")
    return remapped, classes


def classify_sample(classes: set[int]) -> str:
    if not classes:
        return "negative_confounder"
    if classes == {0}:
        return "flame_only"
    if classes == {1}:
        return "smoke_only"
    return "flame_and_smoke"


def stratified_sample(
    items: list[tuple[Path, list[str], str]],
    max_count: int | None,
    neg_ratio: float,
    rng: random.Random,
) -> list[tuple[Path, list[str], str]]:
    """Sample up to max_count items while keeping balanced positive and negative categories."""
    if max_count is None or max_count <= 0 or len(items) <= max_count:
        return items

    buckets: dict[str, list[tuple[Path, list[str], str]]] = defaultdict(list)
    for item in items:
        buckets[item[2]].append(item)

    for bucket in buckets.values():
        rng.shuffle(bucket)

    neg_items = buckets["negative_confounder"]
    target_neg = min(len(neg_items), int(round(max_count * neg_ratio)))
    selected = list(neg_items[:target_neg])

    remaining = max_count - len(selected)
    pos_keys = ["flame_only", "smoke_only", "flame_and_smoke"]
    pos_total = sum(len(buckets[k]) for k in pos_keys)

    if pos_total > 0 and remaining > 0:
        # Proportional stratified allocation across positive categories
        allocated: dict[str, int] = {}
        for k in pos_keys:
            share = int(round(remaining * (len(buckets[k]) / pos_total)))
            allocated[k] = min(len(buckets[k]), share)

        # Adjust rounding difference
        diff = remaining - sum(allocated.values())
        for k in pos_keys:
            if diff == 0:
                break
            if diff > 0 and allocated[k] < len(buckets[k]):
                add = min(diff, len(buckets[k]) - allocated[k])
                allocated[k] += add
                diff -= add
            elif diff < 0 and allocated[k] > 0:
                sub = min(-diff, allocated[k])
                allocated[k] -= sub
                diff += sub

        for k in pos_keys:
            selected.extend(buckets[k][: allocated[k]])

    rng.shuffle(selected)
    return selected


def prepare_dataset(
    zip_path: Path,
    raw_dir: Path,
    output_dir: Path,
    max_train: int | None,
    max_val: int | None,
    max_test: int | None,
    neg_ratio: float,
    seed: int,
) -> dict:
    extract_archive(zip_path, raw_dir)
    splits = discover_split_dirs(raw_dir)
    if "train" not in splits or "val" not in splits:
        raise RuntimeError(f"Could not locate train/val splits inside {raw_dir}. Found: {list(splits)}")

    if output_dir.exists():
        shutil.rmtree(output_dir)

    rng = random.Random(seed)
    limits = {"train": max_train, "val": max_val, "test": max_test}
    stats: dict[str, dict[str, int]] = {}

    for split_name, (img_dir, lbl_dir) in splits.items():
        all_images = sorted(
            p for p in img_dir.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTS
        )
        parsed: list[tuple[Path, list[str], str]] = []
        for img_path in all_images:
            lbl_path = lbl_dir / f"{img_path.stem}.txt"
            lines, cls_set = remap_label_lines(lbl_path)
            category = classify_sample(cls_set)
            parsed.append((img_path, lines, category))

        chosen = stratified_sample(parsed, limits.get(split_name), neg_ratio, rng)

        out_img_dir = output_dir / "images" / split_name
        out_lbl_dir = output_dir / "labels" / split_name
        out_img_dir.mkdir(parents=True, exist_ok=True)
        out_lbl_dir.mkdir(parents=True, exist_ok=True)

        cat_counts: dict[str, int] = defaultdict(int)
        box_counts = {"flame_boxes": 0, "smoke_boxes": 0}
        for img_path, lines, category in chosen:
            dst_img = out_img_dir / img_path.name
            dst_lbl = out_lbl_dir / f"{img_path.stem}.txt"
            shutil.copy2(img_path, dst_img)
            dst_lbl.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
            cat_counts[category] += 1
            for line in lines:
                if line.startswith("0 "):
                    box_counts["flame_boxes"] += 1
                elif line.startswith("1 "):
                    box_counts["smoke_boxes"] += 1

        stats[split_name] = {
            "total_images": len(chosen),
            "source_images": len(all_images),
            "flame_only": cat_counts["flame_only"],
            "smoke_only": cat_counts["smoke_only"],
            "flame_and_smoke": cat_counts["flame_and_smoke"],
            "negative_confounder": cat_counts["negative_confounder"],
            **box_counts,
        }
        print(f"[prepare] {split_name}: {stats[split_name]}")

    summary = {
        "source_dataset": "D-Fire (gaia-solutions-on-demand/DFireDataset via HF mirror)",
        "class_mapping": {"0": "flame", "1": "smoke"},
        "seed": seed,
        "negative_ratio_target": neg_ratio,
        "splits": stats,
    }
    stats_path = output_dir / "dataset_stats.json"
    stats_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"[prepare] Saved dataset summary to {stats_path}")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Prepare D-Fire dataset in YOLO format.")
    parser.add_argument(
        "--zip-path",
        type=Path,
        default=Path("datasets/dfire_yolo_20261016.zip"),
        help="Path to downloaded D-Fire zip archive.",
    )
    parser.add_argument(
        "--raw-dir",
        type=Path,
        default=Path("datasets/dfire_raw"),
        help="Directory to extract raw D-Fire archive.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("datasets/fire_smoke"),
        help="Output YOLO dataset directory (matches vision/configs/data.yaml).",
    )
    parser.add_argument("--max-train", type=int, default=3000, help="Max train images (0 for all).")
    parser.add_argument("--max-val", type=int, default=600, help="Max val images (0 for all).")
    parser.add_argument("--max-test", type=int, default=800, help="Max test images (0 for all).")
    parser.add_argument(
        "--neg-ratio",
        type=float,
        default=0.20,
        help="Target fraction of negative/confounder background images.",
    )
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    prepare_dataset(
        zip_path=args.zip_path,
        raw_dir=args.raw_dir,
        output_dir=args.output_dir,
        max_train=args.max_train if args.max_train > 0 else None,
        max_val=args.max_val if args.max_val > 0 else None,
        max_test=args.max_test if args.max_test > 0 else None,
        neg_ratio=args.neg_ratio,
        seed=args.seed,
    )


if __name__ == "__main__":
    main()

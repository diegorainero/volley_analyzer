"""Build a YOLO pose dataset from the court corner annotations.

Reads frames from data/court_keypoints/raw_frames and labels from
data/court_keypoints/labels/all, splits 85/15 (fixed seed), copies images and
labels into data/court_keypoints/{images,labels}/{train,val} and optionally
zips the full prepared dataset for Colab.

Requires at least 10 annotated frames. Re-runnable: images/ and labels/ trees
are rebuilt from scratch (raw_frames is never touched).

Usage:
    venv/bin/python scripts/build_court_keypoints_dataset.py [--zip [PATH]]
"""
from __future__ import annotations

import argparse
import random
import shutil
import zipfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_FRAMES_DIR = PROJECT_ROOT / "data" / "court_keypoints" / "raw_frames"
DEFAULT_LABELS_DIR = PROJECT_ROOT / "data" / "court_keypoints" / "labels" / "all"
DEFAULT_DATASET_DIR = PROJECT_ROOT / "data" / "court_keypoints"
DEFAULT_ZIP_PATH = PROJECT_ROOT / "colab" / "court_keypoints_dataset.zip"
MIN_ANNOTATED = 10
TRAIN_RATIO = 0.85
RANDOM_SEED = 42


def collect_annotated(
    frames_dir: Path, labels_dir: Path
) -> list[tuple[Path, Path]]:
    """Return (frame_path, label_path) pairs with a valid 4-kpt visible label."""
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from annotate_court_keypoints import CourtAnnotationStore

    store = CourtAnnotationStore(frames_dir, labels_dir)
    pairs: list[tuple[Path, Path]] = []
    for frame in store.list_frames():
        if store.is_annotated(frame):
            pairs.append((frame, store.label_path(frame)))
    return pairs


def split_pairs(
    pairs: list[tuple[Path, Path]], train_ratio: float = TRAIN_RATIO
) -> tuple[list[tuple[Path, Path]], list[tuple[Path, Path]]]:
    """Deterministic 85/15 shuffle split (seeded with RANDOM_SEED)."""
    shuffled = list(pairs)
    random.Random(RANDOM_SEED).shuffle(shuffled)
    n_train = max(1, int(round(len(shuffled) * train_ratio)))
    n_train = min(n_train, len(shuffled) - 1) if len(shuffled) > 1 else len(shuffled)
    return shuffled[:n_train], shuffled[n_train:]


def build_dataset(
    frames_dir: Path,
    labels_dir: Path,
    dataset_dir: Path,
    zip_path: Path | None = None,
) -> dict[str, int]:
    """Copy raw frames + labels into the split layout; optionally zip it.

    Rebuilds images/ and labels/ trees; never touches raw_frames.
    """
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from annotate_court_keypoints import CourtAnnotationStore

    pairs = collect_annotated(frames_dir, labels_dir)
    if len(pairs) < MIN_ANNOTATED:
        raise RuntimeError(
            f"Etichette insufficienti: {len(pairs)} frame annotati su un minimo di "
            f"{MIN_ANNOTATED}.\nAnnota i frame con:\n"
            "  venv/bin/python scripts/annotate_court_keypoints.py"
        )

    for split in ("train", "val"):
        (dataset_dir / "images" / split).mkdir(parents=True, exist_ok=True)
        (dataset_dir / "labels" / split).mkdir(parents=True, exist_ok=True)

    train_pairs, val_pairs = split_pairs(pairs)
    counts = {"train": 0, "val": 0}
    for split, split_pairs_ in (("train", train_pairs), ("val", val_pairs)):
        for frame_path, label_path in split_pairs_:
            shutil.copyfile(
                frame_path, dataset_dir / "images" / split / frame_path.name
            )
            shutil.copyfile(
                label_path, dataset_dir / "labels" / split / label_path.name
            )
            counts[split] += 1

    # Ensure data.yaml is always present in the prepared dataset (zip needs it).
    target_yaml = dataset_dir / "data.yaml"
    if not target_yaml.exists():
        source_yaml = PROJECT_ROOT / "data" / "court_keypoints" / "data.yaml"
        if not source_yaml.exists():
            raise RuntimeError(
                f"data.yaml non trovato: {source_yaml}. "
                "Il dataset non può essere preparato senza questo file."
            )
        shutil.copyfile(source_yaml, target_yaml)

    print(
        f"Dataset creato in {dataset_dir}: "
        f"{counts['train']} train / {counts['val']} val "
        f"(totale {len(pairs)} annotati)"
    )

    if zip_path is not None:
        size_mb = build_zip(dataset_dir, zip_path)
        print(f"Zip creato: {zip_path} ({size_mb:.2f} MB)")

    return counts


def build_zip(dataset_dir: Path, zip_path: Path) -> float:
    """Zip the prepared dataset folder (images, labels, data.yaml)."""
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = zip_path.with_suffix(".zip.tmp")
    with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for file in sorted(dataset_dir.rglob("*")):
            if not file.is_file():
                continue
            rel = file.relative_to(dataset_dir)
            parts = rel.parts
            # only prepared dataset content: images/, labels/, data.yaml
            if parts[0] not in ("images", "labels") and rel.name != "data.yaml":
                continue
            zf.write(file, arcname=str(rel))
    shutil.move(str(tmp_path), str(zip_path))
    return zip_path.stat().st_size / (1024 * 1024)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Prepara il dataset YOLO pose dei 4 angoli del campo"
    )
    parser.add_argument(
        "--frames-dir", type=Path, default=DEFAULT_FRAMES_DIR,
        help=f"Cartella frame grezzi (default: {DEFAULT_FRAMES_DIR})",
    )
    parser.add_argument(
        "--labels-dir", type=Path, default=DEFAULT_LABELS_DIR,
        help=f"Cartella label annotazioni (default: {DEFAULT_LABELS_DIR})",
    )
    parser.add_argument(
        "--dataset-dir", type=Path, default=DEFAULT_DATASET_DIR,
        help=f"Root del dataset preparato (default: {DEFAULT_DATASET_DIR})",
    )
    parser.add_argument(
        "--zip", nargs="?", const=str(DEFAULT_ZIP_PATH), default=None, metavar="PATH",
        help=(
            "Crea anche lo zip del dataset pronto per Colab "
            f"(default: {DEFAULT_ZIP_PATH})"
        ),
    )
    args = parser.parse_args()

    zip_path = Path(args.zip) if args.zip else None
    if zip_path is not None and zip_path.exists():
        zip_path.unlink()

    try:
        build_dataset(args.frames_dir, args.labels_dir, args.dataset_dir, zip_path)
    except RuntimeError as exc:
        print(f"ERRORE: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

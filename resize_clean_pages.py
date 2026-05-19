"""
Resize clean manga pages to match their original page dimensions.

Default input layout:
  original pages: input/original_pages/001.jpg
  clean pages:    input/clean_pages/001.jpg

Default output:
  output/resized_clean_pages/001.jpg

The script does not overwrite source clean images unless --in-place is passed.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path
from typing import Any


IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp")
RESAMPLE_NAMES = ("lanczos", "bicubic", "bilinear", "nearest")


def require_pillow():
    try:
        from PIL import Image
    except ImportError as exc:
        raise RuntimeError(
            "Missing Pillow. Install dependencies first:\n"
            r".\venv\Scripts\python.exe -m pip install -r requirements.txt"
        ) from exc
    return Image


def get_resample_filter(name: str):
    Image = require_pillow()
    resampling = getattr(Image, "Resampling", Image)
    return {
        "lanczos": resampling.LANCZOS,
        "bicubic": resampling.BICUBIC,
        "bilinear": resampling.BILINEAR,
        "nearest": resampling.NEAREST,
    }[name]


def image_size(path: Path) -> tuple[int, int]:
    Image = require_pillow()
    with Image.open(path) as image:
        return image.size


def numeric_stem(path: Path) -> int | None:
    if not path.stem.isdigit():
        return None
    return int(path.stem)


def iter_clean_images(clean_dir: Path) -> list[Path]:
    if not clean_dir.exists():
        return []

    images = [
        path
        for path in clean_dir.iterdir()
        if path.is_file()
        and path.suffix.lower() in IMAGE_EXTENSIONS
        and numeric_stem(path) is not None
    ]
    return sorted(images, key=lambda path: numeric_stem(path) or 0)


def find_original_image(original_dir: Path, page_number: int) -> Path | None:
    for stem in (f"{page_number:03d}", str(page_number)):
        for extension in IMAGE_EXTENSIONS:
            candidate = original_dir / f"{stem}{extension}"
            if candidate.exists():
                return candidate

    if not original_dir.exists():
        return None

    for candidate in sorted(original_dir.iterdir()):
        if not candidate.is_file() or candidate.suffix.lower() not in IMAGE_EXTENSIONS:
            continue
        if numeric_stem(candidate) == page_number:
            return candidate
    return None


def write_jsonl(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, ensure_ascii=False) + "\n")


def reset_report(path: Path, append_report: bool) -> None:
    if append_report:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("", encoding="utf-8")


def save_resized_image(
    clean_image: Path,
    output_image: Path,
    target_size: tuple[int, int],
    resample_name: str,
    quality: int,
) -> None:
    Image = require_pillow()
    resample_filter = get_resample_filter(resample_name)

    with Image.open(clean_image) as source:
        image = source.convert("RGB")

    resized = image.resize(target_size, resample_filter)
    output_image.parent.mkdir(parents=True, exist_ok=True)

    save_kwargs: dict[str, Any] = {}
    if output_image.suffix.lower() in (".jpg", ".jpeg"):
        save_kwargs.update({"quality": quality, "subsampling": 0, "optimize": True})

    resized.save(output_image, **save_kwargs)


def copy_same_size_image(clean_image: Path, output_image: Path) -> None:
    output_image.parent.mkdir(parents=True, exist_ok=True)
    if clean_image.resolve() == output_image.resolve():
        return
    shutil.copy2(clean_image, output_image)


def should_include_page(
    page_number: int,
    start_page: int | None,
    end_page: int | None,
) -> bool:
    if start_page is not None and page_number < start_page:
        return False
    if end_page is not None and page_number > end_page:
        return False
    return True


def process_clean_image(
    clean_image: Path,
    original_dir: Path,
    out_dir: Path,
    in_place: bool,
    resample_name: str,
    quality: int,
    dry_run: bool,
    copy_same_size: bool,
) -> dict[str, Any]:
    page_number = numeric_stem(clean_image)
    if page_number is None:
        return {
            "clean_image": str(clean_image),
            "status": "skipped",
            "reason": "non_numeric_filename",
        }

    original_image = find_original_image(original_dir, page_number)
    if original_image is None:
        return {
            "page": page_number,
            "clean_image": str(clean_image),
            "status": "skipped",
            "reason": "missing_original_image",
        }

    clean_size = image_size(clean_image)
    original_size = image_size(original_image)
    output_image = clean_image if in_place else out_dir / clean_image.name

    result: dict[str, Any] = {
        "page": page_number,
        "status": "resized" if clean_size != original_size else "same_size",
        "original_image": str(original_image),
        "clean_image": str(clean_image),
        "output_image": str(output_image),
        "original_size": list(original_size),
        "clean_size": list(clean_size),
        "target_size": list(original_size),
    }

    if dry_run:
        result["dry_run"] = True
        return result

    if clean_size == original_size:
        if copy_same_size:
            copy_same_size_image(clean_image, output_image)
            result["status"] = "copied_same_size"
        return result

    save_resized_image(
        clean_image=clean_image,
        output_image=output_image,
        target_size=original_size,
        resample_name=resample_name,
        quality=quality,
    )
    return result


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Resize every clean page to match the corresponding original page."
    )
    parser.add_argument("--original-dir", default=Path("input") / "original_pages", type=Path)
    parser.add_argument("--clean-dir", default=Path("input") / "clean_pages", type=Path)
    parser.add_argument("--out-dir", default=Path("output") / "resized_clean_pages", type=Path)
    parser.add_argument(
        "--report",
        default=Path("debug") / "logs" / "resized_clean_pages.jsonl",
        type=Path,
    )
    parser.add_argument("--start-page", type=int)
    parser.add_argument("--end-page", type=int)
    parser.add_argument("--resample", choices=RESAMPLE_NAMES, default="lanczos")
    parser.add_argument("--quality", default=95, type=int)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--append-report", action="store_true")
    parser.add_argument(
        "--no-copy-same-size",
        action="store_true",
        help="Do not copy clean pages that already match the original size.",
    )
    parser.add_argument(
        "--in-place",
        action="store_true",
        help="Overwrite files in --clean-dir. Use only after backing up clean images.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv or sys.argv[1:])

    clean_images = iter_clean_images(args.clean_dir)
    if not clean_images:
        print(f"No clean images found in {args.clean_dir}", file=sys.stderr)
        return 2

    reset_report(args.report, append_report=args.append_report)

    totals = {
        "resized": 0,
        "same_size": 0,
        "copied_same_size": 0,
        "skipped": 0,
    }

    for clean_image in clean_images:
        page_number = numeric_stem(clean_image)
        if page_number is None or not should_include_page(
            page_number, args.start_page, args.end_page
        ):
            continue

        result = process_clean_image(
            clean_image=clean_image,
            original_dir=args.original_dir,
            out_dir=args.out_dir,
            in_place=args.in_place,
            resample_name=args.resample,
            quality=args.quality,
            dry_run=args.dry_run,
            copy_same_size=not args.no_copy_same_size,
        )

        status = result["status"]
        if status in totals:
            totals[status] += 1
        else:
            totals["skipped"] += 1

        write_jsonl(args.report, result)
        page_label = f"{page_number:03d}"
        print(f"{page_label}: {status} -> {result.get('output_image', '')}")

    print(
        "Done. "
        f"resized={totals['resized']}, "
        f"copied_same_size={totals['copied_same_size']}, "
        f"same_size={totals['same_size']}, "
        f"skipped={totals['skipped']}. "
        f"Report: {args.report}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

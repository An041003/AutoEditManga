"""
Create and edit manual speech-bubble boxes for dialogue_pipeline.py.

Manual override files live in debug/manual_boxes/NNN.json. When such a file
exists, the pipeline uses those boxes instead of YOLO detections for that page.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from dialogue_pipeline import (
    READING_ORDER,
    ensure_output_dirs,
    find_image_for_page,
    load_image_size,
    load_manual_boxes,
    save_debug_image,
    write_json,
)


sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def manual_path(output_dirs: dict[str, Path], page_number: int) -> Path:
    return output_dirs["manual_boxes"] / f"{page_number:03d}.json"


def preview_path(output_dirs: dict[str, Path], page_number: int, image_path: Path) -> Path:
    return (
        output_dirs["manual_preview"]
        / f"{page_number:03d}_manual_debug{image_path.suffix.lower()}"
    )


def read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def coords_from_item(item: dict[str, Any]) -> tuple[int, int, int, int]:
    if "bbox" in item:
        bbox = item["bbox"]
        if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
            raise ValueError(f"Invalid bbox value: {bbox!r}")
        raw_x1, raw_y1, raw_x2, raw_y2 = bbox
    else:
        raw_x1 = item["x1"]
        raw_y1 = item["y1"]
        raw_x2 = item["x2"]
        raw_y2 = item["y2"]

    x1 = int(round(float(raw_x1)))
    y1 = int(round(float(raw_y1)))
    x2 = int(round(float(raw_x2)))
    y2 = int(round(float(raw_y2)))
    return min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2)


def normalize_boxes(source_boxes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ordered = []
    for index, item in enumerate(source_boxes, start=1):
        x1, y1, x2, y2 = coords_from_item(item)
        order = item.get("reading_order", item.get("order", index))
        ordered.append(
            {
                "reading_order": int(order),
                "x1": x1,
                "y1": y1,
                "x2": x2,
                "y2": y2,
                "width": x2 - x1,
                "height": y2 - y1,
                "confidence": float(item.get("confidence", 1.0)),
            }
        )

    ordered.sort(key=lambda box: box["reading_order"])
    for index, box in enumerate(ordered, start=1):
        box["reading_order"] = index
    return ordered


def payload_from_boxes(
    page_number: int,
    image_path: Path,
    boxes: list[dict[str, Any]],
    source: str,
) -> dict[str, Any]:
    width, height = load_image_size(image_path)
    normalized = normalize_boxes(boxes)
    return {
        "page": page_number,
        "image": str(image_path),
        "image_width": width,
        "image_height": height,
        "reading_order": READING_ORDER,
        "source": source,
        "boxes": normalized,
    }


def boxes_from_debug_detect(output_dirs: dict[str, Path], page_number: int) -> tuple[list[dict[str, Any]], str] | None:
    path = output_dirs["debug_detect"] / f"{page_number:03d}_detect_debug.json"
    if not path.exists():
        return None
    data = read_json(path)
    boxes = data.get("sorted_boxes")
    if isinstance(boxes, list):
        return boxes, str(path)
    return None


def boxes_from_payload(output_dirs: dict[str, Path], page_number: int) -> tuple[list[dict[str, Any]], str] | None:
    path = output_dirs["json"] / f"{page_number:03d}.json"
    if not path.exists():
        return None
    data = read_json(path)
    boxes = data.get("items")
    if isinstance(boxes, list):
        return boxes, str(path)
    return None


def load_source_boxes(output_dirs: dict[str, Path], page_number: int) -> tuple[list[dict[str, Any]], str]:
    for loader in (boxes_from_payload, boxes_from_debug_detect):
        loaded = loader(output_dirs, page_number)
        if loaded is not None:
            return loaded
    return [], "blank"


def save_manual_boxes(
    output_dirs: dict[str, Path],
    page_number: int,
    original_dir: Path,
    boxes: list[dict[str, Any]],
    source: str,
) -> Path:
    image_path = find_image_for_page(original_dir, page_number)
    if image_path is None:
        raise FileNotFoundError(f"Missing original image for page {page_number:03d}")

    path = manual_path(output_dirs, page_number)
    write_json(path, payload_from_boxes(page_number, image_path, boxes, source))
    return path


def command_init(args: argparse.Namespace) -> int:
    output_dirs = ensure_output_dirs(args.out_dir, args.debug_dir)
    path = manual_path(output_dirs, args.page)
    if path.exists() and not args.force:
        print(f"Manual file already exists: {path}")
        print("Use --force to recreate it.")
        return 0

    image_path = find_image_for_page(args.original_dir, args.page)
    if image_path is None:
        print(f"Missing original image for page {args.page:03d}", file=sys.stderr)
        return 2

    boxes, source = load_source_boxes(output_dirs, args.page)
    write_json(path, payload_from_boxes(args.page, image_path, boxes, source))
    print(f"Wrote manual boxes: {path}")
    print(f"Source: {source}")
    print(f"Boxes: {len(boxes)}")
    return 0


def command_preview(args: argparse.Namespace) -> int:
    output_dirs = ensure_output_dirs(args.out_dir, args.debug_dir)
    path = manual_path(output_dirs, args.page)
    if not path.exists():
        print(f"Missing manual file: {path}", file=sys.stderr)
        return 2

    image_path = find_image_for_page(args.original_dir, args.page)
    if image_path is None:
        print(f"Missing original image for page {args.page:03d}", file=sys.stderr)
        return 2

    boxes = load_manual_boxes(path)
    save_path = preview_path(output_dirs, args.page, image_path)
    save_debug_image(image_path, boxes, save_path)
    print(f"Wrote preview: {save_path}")
    return 0


def command_draw(args: argparse.Namespace) -> int:
    try:
        import cv2
    except ImportError:
        print(
            "Missing opencv-python. Install dependencies with: "
            "python -m pip install -r requirements.txt",
            file=sys.stderr,
        )
        return 2

    output_dirs = ensure_output_dirs(args.out_dir, args.debug_dir)
    image_path = find_image_for_page(args.original_dir, args.page)
    if image_path is None:
        print(f"Missing original image for page {args.page:03d}", file=sys.stderr)
        return 2

    manual = manual_path(output_dirs, args.page)
    if manual.exists() and not args.blank:
        boxes = load_manual_boxes(manual)
        source = str(manual)
    elif args.blank:
        boxes = []
        source = "draw_blank"
    else:
        source_boxes, source = load_source_boxes(output_dirs, args.page)
        boxes = normalize_boxes(source_boxes)

    image = cv2.imread(str(image_path))
    if image is None:
        print(f"OpenCV cannot read image: {image_path}", file=sys.stderr)
        return 2

    height, width = image.shape[:2]
    scale = min(args.max_width / width, args.max_height / height, 1.0)
    display_size = (max(1, int(width * scale)), max(1, int(height * scale)))

    window_name = f"Manual boxes {args.page:03d}"
    state: dict[str, Any] = {
        "drawing": False,
        "start": None,
        "current": None,
        "saved": False,
    }

    def to_original(point_x: int, point_y: int) -> tuple[int, int]:
        original_x = int(round(point_x / scale))
        original_y = int(round(point_y / scale))
        return max(0, min(width, original_x)), max(0, min(height, original_y))

    def point_inside(box: dict[str, Any], point_x: int, point_y: int) -> bool:
        return box["x1"] <= point_x <= box["x2"] and box["y1"] <= point_y <= box["y2"]

    def remove_box_at(point_x: int, point_y: int) -> bool:
        for index in range(len(boxes) - 1, -1, -1):
            if point_inside(boxes[index], point_x, point_y):
                boxes.pop(index)
                return True
        return False

    def renumber() -> None:
        for index, box in enumerate(boxes, start=1):
            box["reading_order"] = index

    def draw_frame() -> None:
        renumber()
        frame = cv2.resize(image, display_size)

        for box in boxes:
            x1 = int(box["x1"] * scale)
            y1 = int(box["y1"] * scale)
            x2 = int(box["x2"] * scale)
            y2 = int(box["y2"] * scale)
            cv2.rectangle(frame, (x1, y1), (x2, y2), (0, 220, 0), 2)
            cv2.rectangle(frame, (x1, y1), (x1 + 34, y1 + 24), (0, 220, 0), -1)
            cv2.putText(
                frame,
                str(box["reading_order"]),
                (x1 + 6, y1 + 18),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.55,
                (255, 255, 255),
                2,
                cv2.LINE_AA,
            )

        if state["drawing"] and state["start"] and state["current"]:
            x1, y1 = state["start"]
            x2, y2 = state["current"]
            cv2.rectangle(
                frame,
                (int(x1 * scale), int(y1 * scale)),
                (int(x2 * scale), int(y2 * scale)),
                (0, 0, 255),
                2,
            )

        cv2.imshow(window_name, frame)

    def on_mouse(event: int, x: int, y: int, flags: int, param: Any) -> None:
        del flags, param
        original_point = to_original(x, y)
        if event == cv2.EVENT_LBUTTONDOWN:
            state["drawing"] = True
            state["start"] = original_point
            state["current"] = original_point
        elif event == cv2.EVENT_MOUSEMOVE and state["drawing"]:
            state["current"] = original_point
        elif event == cv2.EVENT_LBUTTONUP and state["drawing"]:
            state["drawing"] = False
            start = state["start"]
            end = original_point
            state["start"] = None
            state["current"] = None
            if start is None:
                return
            x1, y1 = start
            x2, y2 = end
            x1, x2 = min(x1, x2), max(x1, x2)
            y1, y2 = min(y1, y2), max(y1, y2)
            if x2 - x1 >= 4 and y2 - y1 >= 4:
                boxes.append(
                    {
                        "reading_order": len(boxes) + 1,
                        "x1": x1,
                        "y1": y1,
                        "x2": x2,
                        "y2": y2,
                        "width": x2 - x1,
                        "height": y2 - y1,
                        "confidence": 1.0,
                    }
                )
        elif event == cv2.EVENT_RBUTTONDOWN:
            remove_box_at(*original_point)

    print("OpenCV manual box editor")
    print("  Left drag: add box")
    print("  Right click inside a box: delete box")
    print("  u: undo last box")
    print("  c: clear all boxes")
    print("  s: save and exit")
    print("  q or Esc: quit without saving")
    print(f"  Current boxes: {len(boxes)}")

    cv2.namedWindow(window_name, cv2.WINDOW_NORMAL)
    cv2.resizeWindow(window_name, display_size[0], display_size[1])
    cv2.setMouseCallback(window_name, on_mouse)

    while True:
        draw_frame()
        if cv2.getWindowProperty(window_name, cv2.WND_PROP_VISIBLE) < 1:
            break
        key = cv2.waitKey(20) & 0xFF
        if key in (27, ord("q")):
            break
        if key == ord("u") and boxes:
            boxes.pop()
        elif key == ord("c"):
            boxes.clear()
        elif key == ord("s"):
            save_manual_boxes(output_dirs, args.page, args.original_dir, boxes, source)
            save_path = preview_path(output_dirs, args.page, image_path)
            save_debug_image(image_path, boxes, save_path)
            print(f"Saved: {manual_path(output_dirs, args.page)}")
            print(f"Preview: {save_path}")
            state["saved"] = True
            break

    cv2.destroyWindow(window_name)
    return 0


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Manual speech bubble box editor.")
    parser.add_argument("--out-dir", default=Path("output"), type=Path)
    parser.add_argument("--debug-dir", default=Path("debug"), type=Path)
    parser.add_argument("--original-dir", default=Path("input") / "original_pages", type=Path)

    subparsers = parser.add_subparsers(dest="command", required=True)

    init_parser = subparsers.add_parser("init", help="Create manual JSON from debug data.")
    init_parser.add_argument("--page", required=True, type=int)
    init_parser.add_argument("--force", action="store_true")
    init_parser.set_defaults(func=command_init)

    preview_parser = subparsers.add_parser("preview", help="Draw manual JSON to a preview image.")
    preview_parser.add_argument("--page", required=True, type=int)
    preview_parser.set_defaults(func=command_preview)

    draw_parser = subparsers.add_parser("draw", help="Open an OpenCV window to draw/edit boxes.")
    draw_parser.add_argument("--page", required=True, type=int)
    draw_parser.add_argument("--blank", action="store_true")
    draw_parser.add_argument("--max-width", default=1200, type=int)
    draw_parser.add_argument("--max-height", default=900, type=int)
    draw_parser.set_defaults(func=command_draw)

    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv or sys.argv[1:])
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())

"""
Prepare manga dialogue render payloads according to Agent.md.

This script covers the deterministic stages before GPT rendering:
parse translated dialogue, detect speech bubbles, sort them in manga
reading order, create debug images, build JSON payloads, and write logs.
It intentionally does not upload images to GPT; rendered pages should only
be produced after the debug images and payloads have been reviewed.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any


READING_ORDER = "right_to_left_top_to_bottom"
DEFAULT_BBOX_INSET_RATIO = 0.1
MODEL_URL = (
    "https://huggingface.co/ogkalu/comic-speech-bubble-detector-yolov8m/"
    "resolve/main/comic-speech-bubble-detector.pt"
)
IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp")


def decode_text(path: Path) -> str:
    data = path.read_bytes()
    for encoding in ("utf-8-sig", "utf-8", "cp1258"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def parse_dialogue_file(path: Path) -> dict[int, list[str]]:
    pages: dict[int, list[str]] = {}
    current_page: int | None = None

    for raw_line in decode_text(path).splitlines():
        line = raw_line.strip()
        if not line:
            continue

        if re.fullmatch(r"\d+", line):
            current_page = int(line)
            pages.setdefault(current_page, [])
            continue

        if current_page is not None:
            pages[current_page].append(line)

    return pages


def ensure_output_dirs(out_dir: Path, debug_dir: Path = Path("debug")) -> dict[str, Path]:
    dirs = {
        "debug": debug_dir / "boxes",
        "debug_clean": debug_dir / "clean_boxes",
        "debug_replace": debug_dir / "replace_boxes",
        "debug_detect": debug_dir / "detect",
        "debug_clean_detect": debug_dir / "clean_detect",
        "debug_replace_detect": debug_dir / "replace_detect",
        "json": out_dir / "json",
        "clean_json": out_dir / "clean_json",
        "replace_json": out_dir / "replace_json",
        "manual_boxes": debug_dir / "manual_boxes",
        "manual_preview": debug_dir / "manual_preview",
        "prompts": out_dir / "prompts",
        "clean_prompts": out_dir / "clean_prompts",
        "replace_prompts": out_dir / "replace_prompts",
        "resized_clean": out_dir / "resized_clean_pages",
        "rendered": out_dir / "rendered_pages",
        "replaced": out_dir / "replaced_pages",
        "logs": debug_dir / "logs",
    }
    for directory in dirs.values():
        directory.mkdir(parents=True, exist_ok=True)
    return dirs


def reset_logs(log_dir: Path, append_logs: bool) -> None:
    if append_logs:
        return
    for name in ("skipped_pages.jsonl", "processed_pages.jsonl"):
        (log_dir / name).write_text("", encoding="utf-8")


def to_jsonable(value: Any) -> Any:
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, tuple):
        return [to_jsonable(item) for item in value]
    if isinstance(value, list):
        return [to_jsonable(item) for item in value]
    if isinstance(value, dict):
        return {key: to_jsonable(item) for key, item in value.items()}
    return value


def write_jsonl(path: Path, payload: dict[str, Any]) -> None:
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(to_jsonable(payload), ensure_ascii=False) + "\n")


def find_image_for_page(folder: Path, page_number: int) -> Path | None:
    names = [f"{page_number:03d}", str(page_number)]
    for stem in names:
        for extension in IMAGE_EXTENSIONS:
            candidate = folder / f"{stem}{extension}"
            if candidate.exists():
                return candidate

    if not folder.exists():
        return None

    for candidate in sorted(folder.iterdir()):
        if not candidate.is_file() or candidate.suffix.lower() not in IMAGE_EXTENSIONS:
            continue
        if candidate.stem.isdigit() and int(candidate.stem) == page_number:
            return candidate
    return None


def require_pillow():
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError as exc:
        raise RuntimeError(
            "Missing Pillow. Install dependencies with: "
            "python -m pip install -r requirements.txt"
        ) from exc
    return Image, ImageDraw, ImageFont


def load_image_size(image_path: Path) -> tuple[int, int]:
    Image, _, _ = require_pillow()
    with Image.open(image_path) as image:
        return image.size


def resize_clean_image(
    clean_image: Path,
    target_size: tuple[int, int],
    save_path: Path,
) -> Path:
    Image, _, _ = require_pillow()

    with Image.open(clean_image) as source_image:
        image = source_image.convert("RGB")

    resampling = getattr(Image, "Resampling", Image).LANCZOS
    resized = image.resize(target_size, resampling)
    save_path.parent.mkdir(parents=True, exist_ok=True)
    resized.save(save_path)
    return save_path


def load_yolo_model(model_path: Path):
    if not model_path.exists():
        raise RuntimeError(
            f"Missing YOLO model: {model_path}\n"
            f"Download it from:\n{MODEL_URL}"
        )

    try:
        from ultralytics import YOLO
    except ImportError as exc:
        raise RuntimeError(
            "Missing ultralytics. Install dependencies with: "
            "python -m pip install -r requirements.txt"
        ) from exc

    return YOLO(str(model_path))


def inset_box_edges(
    box: dict[str, Any],
    inset_ratio: float,
    image_size: tuple[int, int] | None = None,
) -> dict[str, Any]:
    adjusted = dict(box)
    ratio = max(0.0, float(inset_ratio))
    if ratio <= 0:
        return adjusted

    width = int(box["x2"] - box["x1"])
    height = int(box["y2"] - box["y1"])
    dx = int(round(width * ratio))
    dy = int(round(height * ratio))

    x1 = int(box["x1"] + dx)
    y1 = int(box["y1"] + dy)
    x2 = int(box["x2"] - dx)
    y2 = int(box["y2"] - dy)
    if image_size is not None:
        image_width, image_height = image_size
        x1 = max(0, min(x1, image_width))
        y1 = max(0, min(y1, image_height))
        x2 = max(0, min(x2, image_width))
        y2 = max(0, min(y2, image_height))

    if x2 <= x1 or y2 <= y1:
        return adjusted

    adjusted["detected_bbox"] = [box["x1"], box["y1"], box["x2"], box["y2"]]
    adjusted["x1"] = x1
    adjusted["y1"] = y1
    adjusted["x2"] = x2
    adjusted["y2"] = y2
    adjusted["width"] = x2 - x1
    adjusted["height"] = y2 - y1
    adjusted["bbox_inset_ratio"] = ratio
    return adjusted


def detect_bubbles(
    model: Any,
    image_path: Path,
    conf: float,
    imgsz: int,
    bbox_inset_ratio: float = DEFAULT_BBOX_INSET_RATIO,
    image_size: tuple[int, int] | None = None,
) -> list[dict[str, Any]]:
    results = model.predict(
        source=str(image_path),
        imgsz=imgsz,
        conf=conf,
        verbose=False,
    )

    boxes: list[dict[str, Any]] = []
    for result in results:
        for index, box in enumerate(result.boxes):
            x1, y1, x2, y2 = map(int, box.xyxy[0].tolist())
            confidence = float(box.conf[0])
            detected_box = {
                "bubble_id": index,
                "x1": x1,
                "y1": y1,
                "x2": x2,
                "y2": y2,
                "width": x2 - x1,
                "height": y2 - y1,
                "confidence": confidence,
            }
            boxes.append(inset_box_edges(detected_box, bbox_inset_ratio, image_size))
    return boxes


def sort_bubbles_manga_order(
    boxes: list[dict[str, Any]],
    y_threshold_ratio: float = 0.5,
) -> list[dict[str, Any]]:
    if not boxes:
        return []

    sorted_by_y = sorted((dict(box) for box in boxes), key=lambda box: box["y1"])
    heights = [box["y2"] - box["y1"] for box in sorted_by_y]
    avg_height = sum(heights) / len(heights)
    y_threshold = avg_height * y_threshold_ratio

    rows: list[list[dict[str, Any]]] = []
    for box in sorted_by_y:
        center_y = (box["y1"] + box["y2"]) / 2
        placed = False

        for row in rows:
            row_centers = [(item["y1"] + item["y2"]) / 2 for item in row]
            row_avg_center = sum(row_centers) / len(row_centers)
            if abs(center_y - row_avg_center) <= y_threshold:
                row.append(box)
                placed = True
                break

        if not placed:
            rows.append([box])

    rows.sort(key=lambda row: min(box["y1"] for box in row))

    ordered: list[dict[str, Any]] = []
    for row in rows:
        ordered.extend(sorted(row, key=lambda box: box["x1"], reverse=True))

    for index, box in enumerate(ordered, start=1):
        box["reading_order"] = index

    return ordered


def bbox_outside_image(box: dict[str, Any], image_size: tuple[int, int]) -> bool:
    width, height = image_size
    return (
        box["x1"] < 0
        or box["y1"] < 0
        or box["x2"] > width
        or box["y2"] > height
        or box["x2"] <= box["x1"]
        or box["y2"] <= box["y1"]
    )


def manual_box_path(manual_box_dir: Path | None, page_number: int) -> Path | None:
    if manual_box_dir is None:
        return None
    path = manual_box_dir / f"{page_number:03d}.json"
    return path if path.exists() else None


def _coords_from_manual_item(item: dict[str, Any]) -> tuple[int, int, int, int]:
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


def load_manual_boxes(path: Path) -> list[dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, list):
        source_items = data
    elif isinstance(data, dict):
        source_items = data.get("boxes") or data.get("items") or data.get("sorted_boxes")
    else:
        source_items = None

    if not isinstance(source_items, list):
        raise ValueError(
            "Manual box file must contain a list or one of: boxes, items, sorted_boxes"
        )

    boxes: list[dict[str, Any]] = []
    for index, item in enumerate(source_items, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"Manual box item #{index} is not an object")

        x1, y1, x2, y2 = _coords_from_manual_item(item)
        order = item.get("reading_order", item.get("order", index))
        box = {
            "bubble_id": item.get("bubble_id", index - 1),
            "manual_box_id": item.get("manual_box_id", index),
            "x1": x1,
            "y1": y1,
            "x2": x2,
            "y2": y2,
            "width": x2 - x1,
            "height": y2 - y1,
            "confidence": float(item.get("confidence", 1.0)),
            "source": "manual",
            "_manual_order": int(order),
        }
        boxes.append(box)

    boxes.sort(key=lambda box: box["_manual_order"])
    for index, box in enumerate(boxes, start=1):
        box["reading_order"] = index
        box.pop("_manual_order", None)
    return boxes


def save_debug_image(image_path: Path, boxes: list[dict[str, Any]], save_path: Path) -> None:
    Image, ImageDraw, ImageFont = require_pillow()

    with Image.open(image_path) as source_image:
        image = source_image.convert("RGB")

    draw = ImageDraw.Draw(image)
    try:
        font = ImageFont.truetype("DejaVuSans-Bold.ttf", 28)
        small_font = ImageFont.truetype("DejaVuSans-Bold.ttf", 18)
    except OSError:
        font = ImageFont.load_default()
        small_font = ImageFont.load_default()

    for box in boxes:
        x1, y1, x2, y2 = box["x1"], box["y1"], box["x2"], box["y2"]
        order = str(box.get("reading_order", "?"))
        confidence = box.get("confidence")

        draw.rectangle([x1, y1, x2, y2], outline="red", width=4)
        draw.rectangle([x1, y1, x1 + 54, y1 + 38], fill="red")
        draw.text((x1 + 8, y1 + 3), order, fill="white", font=font)

        if confidence is not None:
            label = f"{confidence:.2f}"
            draw.text((x1, max(0, y1 - 22)), label, fill="red", font=small_font)

    save_path.parent.mkdir(parents=True, exist_ok=True)
    image.save(save_path)


def build_page_json(
    page_number: int,
    image_size: tuple[int, int],
    boxes: list[dict[str, Any]],
    dialogue_lines: list[str],
) -> dict[str, Any]:
    width, height = image_size
    items = []
    for box, text in zip(boxes, dialogue_lines):
        items.append(
            {
                "order": box["reading_order"],
                "text": text,
                "bbox": [box["x1"], box["y1"], box["x2"], box["y2"]],
            }
        )

    return {
        "page": page_number,
        "image_width": width,
        "image_height": height,
        "reading_order": READING_ORDER,
        "items": items,
    }


def build_render_prompt(page_json: dict[str, Any]) -> str:
    payload = json.dumps(page_json, ensure_ascii=False, indent=2)
    return f"""Bạn là hệ thống đặt chữ lên trang truyện theo kiểu overlay text only.
Tôi sẽ cung cấp một trang truyện đã clean chữ và danh sách thoại kèm bbox.
Nhiệm vụ của bạn là chỉ thêm chữ vào đúng vùng bbox tương ứng.

Yêu cầu bắt buộc:
- Chỉ thêm các nét chữ vào trong các bbox được cung cấp.
- Giữ nguyên toàn bộ nền, nhân vật, panel, nét vẽ, màu sắc, bố cục và kích thước trang.
- Không thêm chi tiết mới.
- Tuyệt đối không vẽ thêm speech bubble, bong bóng thoại, khung thoại, ô trắng, nền trắng, viền, đường bao, shape, panel hoặc bất kỳ vùng nền nào phía sau chữ.
- Bbox chỉ là vùng đặt chữ, không phải yêu cầu tạo khung.
- Nếu bbox có thoại nhưng vị trí đó không có khung/bubble sẵn, hãy viết chữ trực tiếp lên nền truyện tại đúng bbox đó.
- Nếu cần chữ dễ đọc, chỉ điều chỉnh font/kích thước/màu chữ; không tạo nền, không tạo viền bao quanh vùng thoại.
- Không sửa nét vẽ có sẵn.
- Viết tiếng Việt rõ ràng, dễ đọc.
- Tự xuống dòng trong bbox sao cho vừa vùng được chọn.
- Căn giữa chữ trong bbox nếu là thoại thường.
- Với lời dẫn hoặc caption, căn theo vùng bbox phù hợp.
- Không viết chữ ra ngoài bbox.
- Thứ tự thoại đã được xác định theo order, không tự đổi thứ tự.
- Font chữ animeace3.

QUAN TRỌNG NHẤT: kết quả chỉ được khác ảnh đầu vào ở phần chữ mới. Không được tự tạo hoặc vẽ thêm bất kỳ bong bóng/khung/nền/viền nào.

Dữ liệu bbox và thoại:
{payload}
"""


def build_clean_page_json(
    page_number: int,
    image_size: tuple[int, int],
    boxes: list[dict[str, Any]],
) -> dict[str, Any]:
    width, height = image_size
    items = []
    for box in boxes:
        items.append(
            {
                "order": box["reading_order"],
                "bbox": [box["x1"], box["y1"], box["x2"], box["y2"]],
                "confidence": box.get("confidence"),
            }
        )

    return {
        "page": page_number,
        "workflow": "clean",
        "image_width": width,
        "image_height": height,
        "reading_order": READING_ORDER,
        "bbox_inset_ratio": 0.0,
        "items": items,
    }


def build_replace_page_json(
    page_number: int,
    image_size: tuple[int, int],
    boxes: list[dict[str, Any]],
    dialogue_lines: list[str],
) -> dict[str, Any]:
    payload = build_page_json(page_number, image_size, boxes, dialogue_lines)
    payload["workflow"] = "replace"
    payload["bbox_inset_ratio"] = 0.0
    return payload


def build_clean_prompt(page_json: dict[str, Any]) -> str:
    payload = json.dumps(page_json, ensure_ascii=False, indent=2)
    return f"""Bạn là hệ thống clean trang truyện tranh.
Tôi sẽ cung cấp ảnh trang truyện gốc còn chữ và danh sách bbox của các vùng cần xóa chữ.
Nhiệm vụ của bạn là xóa toàn bộ chữ nằm trong đúng các bbox được cung cấp.

Yêu cầu:
- Chỉ xóa chữ trong các bbox.
- Giữ nguyên khung thoại, hình dạng bubble, panel, nhân vật, nền, màu sắc và kích thước trang.
- Không thêm chi tiết mới.
- Không viết lại thoại.
- Không xóa nét vẽ ngoài vùng bbox.
- Làm sạch chữ bằng màu/nền tự nhiên của vùng đó để bubble trống và nhìn giống bản gốc đã được clean.
- Bbox trong dữ liệu là bbox detect đầy đủ, không bị thu nhỏ 10%, hãy dùng đúng vùng này để xóa chữ.
- Trả về ảnh trang truyện đã clean, không chỉ mô tả bằng chữ.

Dữ liệu bbox cần xóa:
{payload}
"""


def build_replace_prompt(page_json: dict[str, Any]) -> str:
    payload = json.dumps(page_json, ensure_ascii=False, indent=2)
    return f"""Bạn là hệ thống replace/typesetting trang truyện tranh.
Tôi sẽ cung cấp ảnh trang truyện gốc còn chữ và danh sách bbox kèm thoại tiếng Việt mới.
Nhiệm vụ của bạn là xử lý trong một lần: xóa chữ cũ trong từng bbox, rồi viết thoại mới vào đúng bbox tương ứng.

Yêu cầu:
- Chỉ thao tác trong các bbox được cung cấp.
- Xóa sạch chữ cũ trong bbox trước khi viết thoại mới.
- Giữ nguyên toàn bộ panel, nhân vật, nền, màu sắc, nét vẽ có sẵn và kích thước trang.
- Không thêm chi tiết mới.
- Tuyệt đối không vẽ thêm speech bubble, bong bóng thoại, khung thoại, ô trắng, nền trắng, viền, đường bao, shape, panel hoặc bất kỳ vùng nền mới nào.
- Bbox chỉ là vùng cần xóa chữ cũ và đặt chữ mới, không phải yêu cầu tạo khung.
- Nếu bbox có thoại nhưng vị trí đó không có khung/bubble sẵn, hãy viết chữ trực tiếp lên nền truyện tại đúng bbox đó.
- Không đổi thứ tự thoại; dùng đúng trường order.
- Viết tiếng Việt rõ, dễ đọc, tự xuống dòng để vừa bbox.
- Căn giữa chữ trong bbox nếu là thoại thường; caption/lời dẫn căn theo vùng bbox phù hợp.
- Không viết chữ ra ngoài bbox.
- Font chữ phong cách animeace3 nếu có thể.
- Bbox trong dữ liệu là bbox detect đầy đủ, không bị thu nhỏ 10%, hãy dùng toàn bộ vùng này để xóa chữ cũ và canh thoại mới.
- Trả về ảnh trang truyện hoàn thiện, không chỉ mô tả bằng chữ.

QUAN TRỌNG NHẤT: không được tự tạo hoặc vẽ thêm bất kỳ bong bóng/khung/nền/viền nào. Chỉ xóa chữ cũ và thêm chữ mới.

Dữ liệu bbox và thoại:
{payload}
"""


def write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(to_jsonable(payload), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def skip_payload(
    page_number: int,
    reason: str,
    original_image: Path | None,
    clean_image: Path | None,
    **extra: Any,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "page": page_number,
        "status": "skipped",
        "reason": reason,
        "original_image": str(original_image) if original_image else None,
        "clean_image": str(clean_image) if clean_image else None,
    }
    payload.update(extra)
    return payload


def save_count_mismatch_debug(
    page_number: int,
    original_image: Path,
    clean_image: Path,
    source_clean_image: Path,
    original_size: tuple[int, int],
    clean_size: tuple[int, int],
    source_clean_size: tuple[int, int],
    raw_boxes: list[dict[str, Any]],
    sorted_boxes: list[dict[str, Any]],
    dialogue_lines: list[str],
    debug_image: Path,
    save_path: Path,
    conf: float,
    imgsz: int,
    y_threshold_ratio: float,
    clean_was_resized: bool,
    box_source: str,
    bbox_inset_ratio: float,
    manual_box_override: Path | None = None,
) -> Path:
    payload = {
        "page": page_number,
        "reason": "count_mismatch",
        "box_source": box_source,
        "num_raw_detected_bubbles": len(raw_boxes),
        "num_sorted_bubbles": len(sorted_boxes),
        "num_dialogue_lines": len(dialogue_lines),
        "original_image": original_image,
        "clean_image": clean_image,
        "source_clean_image": source_clean_image,
        "debug_image": debug_image,
        "original_size": original_size,
        "clean_size_used": clean_size,
        "source_clean_size": source_clean_size,
        "clean_image_was_resized": clean_was_resized,
        "manual_box_override": manual_box_override,
        "detect_params": {
            "conf": conf,
            "imgsz": imgsz,
            "y_threshold_ratio": y_threshold_ratio,
            "bbox_inset_ratio": bbox_inset_ratio,
        },
        "raw_boxes": raw_boxes,
        "sorted_boxes": sorted_boxes,
        "dialogue_lines": [
            {"line_number": index, "text": text}
            for index, text in enumerate(dialogue_lines, start=1)
        ],
    }
    write_json(save_path, payload)
    return save_path


def process_page(
    page_number: int,
    dialogue_lines: list[str],
    model: Any,
    original_dir: Path,
    clean_dir: Path,
    output_dirs: dict[str, Path],
    conf: float,
    imgsz: int,
    y_threshold_ratio: float,
    bbox_inset_ratio: float,
    resize_clean_on_mismatch: bool,
    manual_box_dir: Path | None = None,
) -> dict[str, Any]:
    original_image = find_image_for_page(original_dir, page_number)
    clean_image = find_image_for_page(clean_dir, page_number)

    if original_image is None:
        return skip_payload(page_number, "missing_original_image", None, clean_image)
    if clean_image is None:
        return skip_payload(page_number, "missing_clean_image", original_image, None)

    original_size = load_image_size(original_image)
    clean_size = load_image_size(clean_image)
    source_clean_image = clean_image
    source_clean_size = clean_size
    clean_was_resized = False
    if original_size != clean_size:
        if not resize_clean_on_mismatch:
            return skip_payload(
                page_number,
                "image_size_mismatch",
                original_image,
                clean_image,
                original_size=original_size,
                clean_size=clean_size,
            )

        resized_clean_image = output_dirs["resized_clean"] / clean_image.name
        resize_clean_image(clean_image, original_size, resized_clean_image)
        clean_image = resized_clean_image
        clean_size = original_size
        clean_was_resized = True

    manual_override = manual_box_path(manual_box_dir, page_number)
    if manual_override is not None:
        raw_boxes = []
        sorted_boxes = load_manual_boxes(manual_override)
        box_source = "manual"
        applied_bbox_inset_ratio = 0.0
    else:
        raw_boxes = detect_bubbles(
            model,
            original_image,
            conf=conf,
            imgsz=imgsz,
            bbox_inset_ratio=bbox_inset_ratio,
            image_size=original_size,
        )
        sorted_boxes = sort_bubbles_manga_order(raw_boxes, y_threshold_ratio=y_threshold_ratio)
        box_source = "detected"
        applied_bbox_inset_ratio = bbox_inset_ratio

    debug_path = output_dirs["debug"] / f"{page_number:03d}_debug{original_image.suffix.lower()}"
    save_debug_image(original_image, sorted_boxes, debug_path)

    if not sorted_boxes:
        return skip_payload(
            page_number,
            "no_bubbles_detected",
            original_image,
            clean_image,
            debug_image=debug_path,
            num_dialogue_lines=len(dialogue_lines),
            box_source=box_source,
            bbox_inset_ratio=applied_bbox_inset_ratio,
            manual_box_override=manual_override,
        )

    invalid_boxes = [
        box for box in sorted_boxes if bbox_outside_image(box, original_size)
    ]
    if invalid_boxes:
        return skip_payload(
            page_number,
            "bbox_outside_image",
            original_image,
            clean_image,
            debug_image=debug_path,
            invalid_boxes=invalid_boxes,
            box_source=box_source,
            bbox_inset_ratio=applied_bbox_inset_ratio,
            manual_box_override=manual_override,
        )

    if len(sorted_boxes) != len(dialogue_lines):
        detect_debug_path = (
            output_dirs["debug_detect"] / f"{page_number:03d}_detect_debug.json"
        )
        save_count_mismatch_debug(
            page_number=page_number,
            original_image=original_image,
            clean_image=clean_image,
            source_clean_image=source_clean_image,
            original_size=original_size,
            clean_size=clean_size,
            source_clean_size=source_clean_size,
            raw_boxes=raw_boxes,
            sorted_boxes=sorted_boxes,
            dialogue_lines=dialogue_lines,
            debug_image=debug_path,
            save_path=detect_debug_path,
            conf=conf,
            imgsz=imgsz,
            y_threshold_ratio=y_threshold_ratio,
            clean_was_resized=clean_was_resized,
            box_source=box_source,
            bbox_inset_ratio=applied_bbox_inset_ratio,
            manual_box_override=manual_override,
        )
        return skip_payload(
            page_number,
            "count_mismatch",
            original_image,
            clean_image,
            debug_image=debug_path,
            detect_debug_json=detect_debug_path,
            num_detected_bubbles=len(sorted_boxes),
            num_dialogue_lines=len(dialogue_lines),
            box_source=box_source,
            bbox_inset_ratio=applied_bbox_inset_ratio,
            manual_box_override=manual_override,
        )

    page_json = build_page_json(page_number, clean_size, sorted_boxes, dialogue_lines)
    json_path = output_dirs["json"] / f"{page_number:03d}.json"
    prompt_path = output_dirs["prompts"] / f"{page_number:03d}_prompt.txt"

    write_json(json_path, page_json)
    prompt_path.write_text(build_render_prompt(page_json), encoding="utf-8")

    return {
        "page": page_number,
        "status": "payload_ready",
        "num_bubbles": len(sorted_boxes),
        "num_dialogue_lines": len(dialogue_lines),
        "original_image": str(original_image),
        "clean_image": str(clean_image),
        "clean_image_was_resized": clean_was_resized,
        "box_source": box_source,
        "bbox_inset_ratio": applied_bbox_inset_ratio,
        "manual_box_override": str(manual_override) if manual_override else None,
        "source_clean_image": str(source_clean_image),
        "source_clean_size": source_clean_size,
        "debug_image": str(debug_path),
        "json": str(json_path),
        "prompt": str(prompt_path),
        "expected_render_output": str(output_dirs["rendered"] / clean_image.name),
    }


def process_direct_gpt_page(
    workflow: str,
    page_number: int,
    dialogue_lines: list[str],
    model: Any,
    original_dir: Path,
    output_dirs: dict[str, Path],
    conf: float,
    imgsz: int,
    y_threshold_ratio: float,
    manual_box_dir: Path | None = None,
) -> dict[str, Any]:
    if workflow not in {"clean", "replace"}:
        raise ValueError(f"Unsupported direct GPT workflow: {workflow}")

    original_image = find_image_for_page(original_dir, page_number)
    if original_image is None:
        return skip_payload(page_number, "missing_original_image", None, None, workflow=workflow)

    original_size = load_image_size(original_image)
    manual_override = manual_box_path(manual_box_dir, page_number)
    if manual_override is not None:
        raw_boxes = []
        sorted_boxes = load_manual_boxes(manual_override)
        box_source = "manual"
    else:
        raw_boxes = detect_bubbles(
            model,
            original_image,
            conf=conf,
            imgsz=imgsz,
            bbox_inset_ratio=0.0,
            image_size=original_size,
        )
        sorted_boxes = sort_bubbles_manga_order(raw_boxes, y_threshold_ratio=y_threshold_ratio)
        box_source = "detected"

    debug_key = "debug_clean" if workflow == "clean" else "debug_replace"
    detect_key = "debug_clean_detect" if workflow == "clean" else "debug_replace_detect"
    json_key = "clean_json" if workflow == "clean" else "replace_json"
    prompt_key = "clean_prompts" if workflow == "clean" else "replace_prompts"
    prompt_suffix = "clean_prompt" if workflow == "clean" else "replace_prompt"

    debug_path = output_dirs[debug_key] / f"{page_number:03d}_{workflow}_debug{original_image.suffix.lower()}"
    save_debug_image(original_image, sorted_boxes, debug_path)

    if not sorted_boxes:
        return skip_payload(
            page_number,
            "no_bubbles_detected",
            original_image,
            None,
            workflow=workflow,
            debug_image=debug_path,
            box_source=box_source,
            bbox_inset_ratio=0.0,
            manual_box_override=manual_override,
        )

    invalid_boxes = [box for box in sorted_boxes if bbox_outside_image(box, original_size)]
    if invalid_boxes:
        return skip_payload(
            page_number,
            "bbox_outside_image",
            original_image,
            None,
            workflow=workflow,
            debug_image=debug_path,
            invalid_boxes=invalid_boxes,
            box_source=box_source,
            bbox_inset_ratio=0.0,
            manual_box_override=manual_override,
        )

    if workflow == "replace" and len(sorted_boxes) != len(dialogue_lines):
        detect_debug_path = output_dirs[detect_key] / f"{page_number:03d}_{workflow}_detect_debug.json"
        write_json(
            detect_debug_path,
            {
                "page": page_number,
                "workflow": workflow,
                "reason": "count_mismatch",
                "box_source": box_source,
                "num_raw_detected_bubbles": len(raw_boxes),
                "num_sorted_bubbles": len(sorted_boxes),
                "num_dialogue_lines": len(dialogue_lines),
                "original_image": original_image,
                "debug_image": debug_path,
                "original_size": original_size,
                "detect_params": {
                    "conf": conf,
                    "imgsz": imgsz,
                    "y_threshold_ratio": y_threshold_ratio,
                    "bbox_inset_ratio": 0.0,
                },
                "raw_boxes": raw_boxes,
                "sorted_boxes": sorted_boxes,
                "dialogue_lines": [
                    {"line_number": index, "text": text}
                    for index, text in enumerate(dialogue_lines, start=1)
                ],
            },
        )
        return skip_payload(
            page_number,
            "count_mismatch",
            original_image,
            None,
            workflow=workflow,
            debug_image=debug_path,
            detect_debug_json=detect_debug_path,
            num_detected_bubbles=len(sorted_boxes),
            num_dialogue_lines=len(dialogue_lines),
            box_source=box_source,
            bbox_inset_ratio=0.0,
            manual_box_override=manual_override,
        )

    if workflow == "clean":
        page_json = build_clean_page_json(page_number, original_size, sorted_boxes)
        prompt = build_clean_prompt(page_json)
    else:
        page_json = build_replace_page_json(page_number, original_size, sorted_boxes, dialogue_lines)
        prompt = build_replace_prompt(page_json)

    json_path = output_dirs[json_key] / f"{page_number:03d}.json"
    prompt_path = output_dirs[prompt_key] / f"{page_number:03d}_{prompt_suffix}.txt"
    write_json(json_path, page_json)
    prompt_path.write_text(prompt, encoding="utf-8")

    return {
        "page": page_number,
        "workflow": workflow,
        "status": "payload_ready",
        "num_bubbles": len(sorted_boxes),
        "num_dialogue_lines": len(dialogue_lines),
        "original_image": str(original_image),
        "box_source": box_source,
        "bbox_inset_ratio": 0.0,
        "manual_box_override": str(manual_override) if manual_override else None,
        "debug_image": str(debug_path),
        "json": str(json_path),
        "prompt": str(prompt_path),
    }


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Prepare bbox/dialogue payloads for manga GPT rendering."
    )
    parser.add_argument(
        "--workflow",
        choices=("type", "clean", "replace"),
        default="type",
        help=(
            "type: old clean-page typesetting flow; "
            "clean: detect full boxes and prepare original-page clean payloads; "
            "replace: detect full boxes and prepare one-shot clean+type payloads."
        ),
    )
    parser.add_argument("--dialogue-file", default=Path("input") / "dialogues" / "1.md", type=Path)
    parser.add_argument("--original-dir", default=Path("input") / "original_pages", type=Path)
    parser.add_argument("--clean-dir", default=Path("output") / "resized_clean_pages", type=Path)
    parser.add_argument(
        "--model-path",
        default=Path("input") / "models" / "comic-speech-bubble-detector.pt",
        type=Path,
    )
    parser.add_argument("--out-dir", default=Path("output"), type=Path)
    parser.add_argument("--debug-dir", default=Path("debug"), type=Path)
    parser.add_argument("--start-page", type=int)
    parser.add_argument("--end-page", type=int)
    parser.add_argument("--max-pages", type=int)
    parser.add_argument("--conf", default=0.6, type=float)
    parser.add_argument("--imgsz", default=1024, type=int)
    parser.add_argument("--y-threshold-ratio", default=0.5, type=float)
    parser.add_argument(
        "--bbox-inset-ratio",
        default=DEFAULT_BBOX_INSET_RATIO,
        type=float,
        help=(
            "Inset each detected bbox edge by this ratio of its width/height. "
            "Default 0.1 means every detected edge is pulled inward by 10%%."
        ),
    )
    parser.add_argument(
        "--manual-box-dir",
        type=Path,
        help=(
            "Directory containing manual override files like 018.json. "
            "Defaults to debug/manual_boxes."
        ),
    )
    parser.add_argument(
        "--resize-clean-on-mismatch",
        action="store_true",
        help=(
            "Resize mismatched clean pages into output/resized_clean_pages and "
            "use them for payload generation instead of skipping."
        ),
    )
    parser.add_argument("--append-logs", action="store_true")
    return parser.parse_args(argv)


def select_pages(
    dialogues: dict[int, list[str]],
    start_page: int | None,
    end_page: int | None,
    max_pages: int | None,
) -> list[tuple[int, list[str]]]:
    selected = []
    for page_number in sorted(dialogues):
        if start_page is not None and page_number < start_page:
            continue
        if end_page is not None and page_number > end_page:
            continue
        selected.append((page_number, dialogues[page_number]))
        if max_pages is not None and len(selected) >= max_pages:
            break
    return selected


def select_image_pages(
    original_dir: Path,
    start_page: int | None,
    end_page: int | None,
    max_pages: int | None,
) -> list[tuple[int, list[str]]]:
    selected = []
    if not original_dir.exists():
        return selected

    page_numbers = []
    for path in sorted(original_dir.iterdir()):
        if not path.is_file() or path.suffix.lower() not in IMAGE_EXTENSIONS:
            continue
        if path.stem.isdigit():
            page_numbers.append(int(path.stem))

    for page_number in sorted(set(page_numbers)):
        if start_page is not None and page_number < start_page:
            continue
        if end_page is not None and page_number > end_page:
            continue
        selected.append((page_number, []))
        if max_pages is not None and len(selected) >= max_pages:
            break
    return selected


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv or sys.argv[1:])
    output_dirs = ensure_output_dirs(args.out_dir, args.debug_dir)
    manual_box_dir = args.manual_box_dir or output_dirs["manual_boxes"]
    reset_logs(output_dirs["logs"], append_logs=args.append_logs)

    if args.workflow in {"type", "replace"} and not args.dialogue_file.exists():
        print(f"Missing dialogue file: {args.dialogue_file}", file=sys.stderr)
        return 2

    dialogues = parse_dialogue_file(args.dialogue_file) if args.dialogue_file.exists() else {}
    if args.workflow == "clean":
        pages = select_image_pages(args.original_dir, args.start_page, args.end_page, args.max_pages)
    else:
        pages = select_pages(dialogues, args.start_page, args.end_page, args.max_pages)
    if not pages:
        label = "image" if args.workflow == "clean" else "dialogue"
        print(f"No {label} pages selected.", file=sys.stderr)
        return 2

    try:
        model = load_yolo_model(args.model_path)
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    processed_count = 0
    skipped_count = 0
    skipped_log = output_dirs["logs"] / (
        "skipped_pages.jsonl" if args.workflow == "type" else f"{args.workflow}_skipped_pages.jsonl"
    )
    processed_log = output_dirs["logs"] / (
        "processed_pages.jsonl" if args.workflow == "type" else f"{args.workflow}_processed_pages.jsonl"
    )

    for page_number, dialogue_lines in pages:
        if args.workflow == "clean":
            dialogue_lines = dialogues.get(page_number, [])
        print(f"Processing {args.workflow} page {page_number:03d}...")
        try:
            if args.workflow == "type":
                result = process_page(
                    page_number=page_number,
                    dialogue_lines=dialogue_lines,
                    model=model,
                    original_dir=args.original_dir,
                    clean_dir=args.clean_dir,
                    output_dirs=output_dirs,
                    conf=args.conf,
                    imgsz=args.imgsz,
                    y_threshold_ratio=args.y_threshold_ratio,
                    bbox_inset_ratio=args.bbox_inset_ratio,
                    resize_clean_on_mismatch=args.resize_clean_on_mismatch,
                    manual_box_dir=manual_box_dir,
                )
            else:
                result = process_direct_gpt_page(
                    workflow=args.workflow,
                    page_number=page_number,
                    dialogue_lines=dialogue_lines,
                    model=model,
                    original_dir=args.original_dir,
                    output_dirs=output_dirs,
                    conf=args.conf,
                    imgsz=args.imgsz,
                    y_threshold_ratio=args.y_threshold_ratio,
                    manual_box_dir=manual_box_dir,
                )
        except Exception as exc:
            result = skip_payload(
                page_number,
                "pipeline_error",
                find_image_for_page(args.original_dir, page_number),
                find_image_for_page(args.clean_dir, page_number) if args.workflow == "type" else None,
                workflow=args.workflow,
                error=str(exc),
            )

        if result["status"] == "payload_ready":
            processed_count += 1
            write_jsonl(processed_log, result)
            print(f"  payload ready: {result['json']}")
        else:
            skipped_count += 1
            write_jsonl(skipped_log, result)
            print(f"  skipped: {result['reason']}")

    summary = {
        "workflow": args.workflow,
        "selected_pages": len(pages),
        "payload_ready": processed_count,
        "skipped": skipped_count,
        "output_dir": str(args.out_dir),
    }
    summary_name = "run_summary.json" if args.workflow == "type" else f"{args.workflow}_run_summary.json"
    write_json(output_dirs["logs"] / summary_name, summary)

    print(
        f"Done. payload_ready={processed_count}, skipped={skipped_count}. "
        f"Logs: {output_dirs['logs']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

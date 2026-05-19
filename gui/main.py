from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import Qt, QProcess, QRectF, QSize, Signal
from PySide6.QtGui import QAction, QColor, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QGraphicsRectItem,
    QGraphicsScene,
    QGraphicsSimpleTextItem,
    QGraphicsView,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)


IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp")
READING_ORDER = "right_to_left_top_to_bottom"

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def rel(path: Path) -> str:
    try:
        return path.relative_to(PROJECT_ROOT).as_posix()
    except ValueError:
        return str(path)


def numeric_stem(path: Path) -> int | None:
    return int(path.stem) if path.stem.isdigit() else None


def find_page_file(folder: Path, page: int) -> Path | None:
    for stem in (f"{page:03d}", str(page)):
        for suffix in IMAGE_EXTENSIONS:
            candidate = folder / f"{stem}{suffix}"
            if candidate.exists():
                return candidate
    if not folder.exists():
        return None
    for candidate in sorted(folder.iterdir()):
        if candidate.is_file() and candidate.suffix.lower() in IMAGE_EXTENSIONS:
            if numeric_stem(candidate) == page:
                return candidate
    return None


def find_named_page_file(folder: Path, page: int, pattern: str) -> Path | None:
    if not folder.exists():
        return None
    matches = sorted(folder.glob(pattern.format(page=f"{page:03d}")))
    return matches[0] if matches else None


def read_json(path: Path) -> dict[str, Any] | list[Any] | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def decode_text(path: Path) -> str:
    if not path.exists():
        return ""
    data = path.read_bytes()
    for encoding in ("utf-8-sig", "utf-8", "cp1258"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def parse_dialogues(path: Path) -> dict[int, list[str]]:
    pages: dict[int, list[str]] = {}
    current_page: int | None = None
    for raw_line in decode_text(path).splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if re.fullmatch(r"\d+", line):
            current_page = int(line)
            pages.setdefault(current_page, [])
        elif current_page is not None:
            pages[current_page].append(line)
    return pages


def write_dialogue_page(path: Path, page_number: int, dialogue_lines: list[str]) -> None:
    raw_lines = decode_text(path).splitlines() if path.exists() else []
    page_markers: list[tuple[int, int]] = []
    for index, raw_line in enumerate(raw_lines):
        stripped = raw_line.strip()
        if re.fullmatch(r"\d+", stripped):
            page_markers.append((int(stripped), index))

    new_block = [str(page_number), *dialogue_lines, ""]
    start_index: int | None = None
    end_index = len(raw_lines)

    for marker_index, (page, line_index) in enumerate(page_markers):
        if page != page_number:
            continue
        start_index = line_index
        if marker_index + 1 < len(page_markers):
            end_index = page_markers[marker_index + 1][1]
        break

    if start_index is None:
        updated = list(raw_lines)
        if updated and updated[-1].strip():
            updated.append("")
        updated.extend(new_block)
    else:
        updated = raw_lines[:start_index] + new_block + raw_lines[end_index:]

    while updated and not updated[-1].strip():
        updated.pop()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(updated) + "\n", encoding="utf-8")


def page_numbers_from_folder(folder: Path) -> set[int]:
    if not folder.exists():
        return set()
    pages: set[int] = set()
    for path in folder.iterdir():
        if path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS + (".json",):
            number = numeric_stem(path)
            if number is not None:
                pages.add(number)
    return pages


def count_json_items(path: Path) -> int | None:
    data = read_json(path)
    if isinstance(data, dict):
        for key in ("items", "boxes", "sorted_boxes"):
            value = data.get(key)
            if isinstance(value, list):
                return len(value)
    if isinstance(data, list):
        return len(data)
    return None


def count_detect_boxes(path: Path) -> int | None:
    data = read_json(path)
    if isinstance(data, dict):
        if isinstance(data.get("num_sorted_bubbles"), int):
            return data["num_sorted_bubbles"]
        boxes = data.get("sorted_boxes")
        if isinstance(boxes, list):
            return len(boxes)
    return None


def latest_log_lines(log_dir: Path, limit: int = 80) -> list[tuple[str, str, str, str, str]]:
    rows: list[tuple[str, str, str, str, str]] = []
    if not log_dir.exists():
        return rows

    for path in sorted(log_dir.glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines()[-limit:]:
            if not line.strip():
                continue
            try:
                data = json.loads(line)
            except json.JSONDecodeError:
                rows.append(("", "INFO", path.name, line[:160], "Mới"))
                continue

            status = str(data.get("status") or data.get("reason") or "Mới")
            page = data.get("page")
            message_parts = []
            if page is not None:
                message_parts.append(f"Page {int(page):03d}")
            for key in ("reason", "status", "error"):
                if data.get(key):
                    message_parts.append(str(data[key]))
            if not message_parts:
                message_parts.append(json.dumps(data, ensure_ascii=False)[:160])
            level = "ERROR" if "failed" in status or "error" in data else "WARN" if "mismatch" in status or "skipped" in status else "INFO"
            rows.append(("", level, path.name, " - ".join(message_parts), status))
    return rows[-limit:]


@dataclass
class PageInfo:
    page: int
    original: Path | None = None
    clean: Path | None = None
    resized: Path | None = None
    debug_box: Path | None = None
    detect_debug: Path | None = None
    manual: Path | None = None
    manual_preview: Path | None = None
    json_payload: Path | None = None
    prompt: Path | None = None
    rendered: Path | None = None
    clean_debug_box: Path | None = None
    clean_json_payload: Path | None = None
    clean_prompt: Path | None = None
    replace_debug_box: Path | None = None
    replace_json_payload: Path | None = None
    replace_prompt: Path | None = None
    replaced: Path | None = None
    dialogue_lines: list[str] = field(default_factory=list)
    boxes: int | None = None
    status: str = "Not processed"

    @property
    def label(self) -> str:
        return f"{self.page:03d}.png"


class ProjectState:
    def __init__(self, root: Path):
        self.root = root
        self.input_dir = root / "input"
        self.debug_dir = root / "debug"
        self.output_dir = root / "output"
        self.dialogue_file = self.input_dir / "dialogues" / "1.md"
        self.original_dir = self.input_dir / "original_pages"
        self.clean_dir = self.input_dir / "clean_pages"
        self.model_path = self.input_dir / "models" / "comic-speech-bubble-detector.pt"
        self.resized_dir = self.output_dir / "resized_clean_pages"
        self.json_dir = self.output_dir / "json"
        self.clean_json_dir = self.output_dir / "clean_json"
        self.replace_json_dir = self.output_dir / "replace_json"
        self.prompt_dir = self.output_dir / "prompts"
        self.clean_prompt_dir = self.output_dir / "clean_prompts"
        self.replace_prompt_dir = self.output_dir / "replace_prompts"
        self.rendered_dir = self.output_dir / "rendered_pages"
        self.replaced_dir = self.output_dir / "replaced_pages"
        self.debug_boxes_dir = self.debug_dir / "boxes"
        self.clean_debug_boxes_dir = self.debug_dir / "clean_boxes"
        self.replace_debug_boxes_dir = self.debug_dir / "replace_boxes"
        self.detect_dir = self.debug_dir / "detect"
        self.manual_dir = self.debug_dir / "manual_boxes"
        self.manual_preview_dir = self.debug_dir / "manual_preview"
        self.log_dir = self.debug_dir / "logs"
        self.dialogues: dict[int, list[str]] = {}
        self.pages: list[PageInfo] = []

    def scan(self) -> None:
        self.dialogues = parse_dialogues(self.dialogue_file)
        page_numbers = set(self.dialogues)
        for folder in (
            self.original_dir,
            self.clean_dir,
            self.resized_dir,
            self.json_dir,
            self.clean_json_dir,
            self.replace_json_dir,
            self.rendered_dir,
            self.replaced_dir,
            self.manual_dir,
        ):
            page_numbers |= page_numbers_from_folder(folder)

        pages: list[PageInfo] = []
        for page in sorted(page_numbers):
            info = PageInfo(page=page, dialogue_lines=self.dialogues.get(page, []))
            info.original = find_page_file(self.original_dir, page)
            info.clean = find_page_file(self.clean_dir, page)
            info.resized = find_page_file(self.resized_dir, page)
            info.debug_box = find_page_file(self.debug_boxes_dir, page)
            info.clean_debug_box = find_named_page_file(self.clean_debug_boxes_dir, page, "{page}_clean_debug.*")
            info.replace_debug_box = find_named_page_file(self.replace_debug_boxes_dir, page, "{page}_replace_debug.*")
            info.manual_preview = find_page_file(self.manual_preview_dir, page)
            info.rendered = find_page_file(self.rendered_dir, page)
            info.replaced = find_page_file(self.replaced_dir, page)
            info.detect_debug = self.detect_dir / f"{page:03d}_detect_debug.json"
            if not info.detect_debug.exists():
                info.detect_debug = None
            info.manual = self.manual_dir / f"{page:03d}.json"
            if not info.manual.exists():
                info.manual = None
            info.json_payload = self.json_dir / f"{page:03d}.json"
            if not info.json_payload.exists():
                info.json_payload = None
            info.prompt = self.prompt_dir / f"{page:03d}_prompt.txt"
            if not info.prompt.exists():
                info.prompt = None
            info.clean_json_payload = self.clean_json_dir / f"{page:03d}.json"
            if not info.clean_json_payload.exists():
                info.clean_json_payload = None
            info.clean_prompt = self.clean_prompt_dir / f"{page:03d}_clean_prompt.txt"
            if not info.clean_prompt.exists():
                info.clean_prompt = None
            info.replace_json_payload = self.replace_json_dir / f"{page:03d}.json"
            if not info.replace_json_payload.exists():
                info.replace_json_payload = None
            info.replace_prompt = self.replace_prompt_dir / f"{page:03d}_replace_prompt.txt"
            if not info.replace_prompt.exists():
                info.replace_prompt = None

            info.boxes = self.box_count_for(info)
            info.status = self.status_for(info)
            pages.append(info)
        self.pages = pages

    def box_count_for(self, info: PageInfo) -> int | None:
        if info.manual:
            count = count_json_items(info.manual)
            if count is not None:
                return count
        if info.json_payload:
            count = count_json_items(info.json_payload)
            if count is not None:
                return count
        if info.replace_json_payload:
            count = count_json_items(info.replace_json_payload)
            if count is not None:
                return count
        if info.clean_json_payload:
            count = count_json_items(info.clean_json_payload)
            if count is not None:
                return count
        if info.detect_debug:
            count = count_detect_boxes(info.detect_debug)
            if count is not None:
                return count
        return None

    def status_for(self, info: PageInfo) -> str:
        if info.replaced:
            return "Replaced"
        if info.rendered:
            return "Rendered"
        if info.replace_json_payload:
            return "Replace ready"
        if info.clean_json_payload:
            return "Clean ready"
        if info.json_payload:
            return "Payload ready"
        if info.detect_debug:
            return "Count mismatch"
        if info.manual:
            return "Manual boxes"
        if info.debug_box:
            return "Detect OK"
        if info.resized:
            return "Clean resized"
        if not info.clean and not info.resized:
            return "Missing clean"
        if not info.original:
            return "Missing original"
        return "Not processed"

    def page(self, page_number: int) -> PageInfo | None:
        for info in self.pages:
            if info.page == page_number:
                return info
        return None


class ImagePreview(QLabel):
    def __init__(self, empty_text: str = "Chưa có ảnh"):
        super().__init__(empty_text)
        self.setAlignment(Qt.AlignCenter)
        self.setMinimumSize(360, 280)
        self.setScaledContents(False)
        self.path: Path | None = None
        self.pixmap_original: QPixmap | None = None
        self.setObjectName("imagePreview")

    def load_path(self, path: Path | None) -> None:
        self.path = path
        if path and path.exists():
            pixmap = QPixmap(str(path))
            if not pixmap.isNull():
                self.pixmap_original = pixmap
                self.update_pixmap()
                return
        self.pixmap_original = None
        self.setText("Chưa có ảnh")

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.update_pixmap()

    def update_pixmap(self) -> None:
        if not self.pixmap_original:
            return
        scaled = self.pixmap_original.scaled(
            self.size() - QSize(24, 24),
            Qt.KeepAspectRatio,
            Qt.SmoothTransformation,
        )
        self.setPixmap(scaled)


class Badge(QLabel):
    COLORS = {
        "Rendered": ("#ede9fe", "#6d28d9"),
        "Payload ready": ("#dbeafe", "#1d4ed8"),
        "Detect OK": ("#dcfce7", "#15803d"),
        "Count mismatch": ("#fee2e2", "#dc2626"),
        "Missing clean": ("#ffedd5", "#ea580c"),
        "Manual boxes": ("#f5e8ff", "#7c3aed"),
        "Clean resized": ("#e0f2fe", "#0369a1"),
        "Running": ("#ffedd5", "#ea580c"),
        "Ready": ("#dbeafe", "#1d4ed8"),
        "Failed": ("#fee2e2", "#dc2626"),
    }

    def __init__(self, text: str):
        super().__init__(text)
        bg, fg = self.COLORS.get(text, ("#f3f4f6", "#374151"))
        self.setStyleSheet(
            f"background-color: {bg}; color: {fg}; border-radius: 6px; "
            "padding: 4px 8px; font-weight: bold;"
        )


class DialogueLineEdit(QLineEdit):
    split_requested = Signal(object)

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and event.modifiers() == Qt.NoModifier:
            self.split_requested.emit(self)
            event.accept()
            return
        super().keyPressEvent(event)


class DialogueListWidget(QListWidget):
    rows_reordered = Signal()

    def dropEvent(self, event) -> None:
        super().dropEvent(event)
        self.rows_reordered.emit()


class DialogueDragHandle(QLabel):
    def __init__(self, editor: Any, input_widget: DialogueLineEdit):
        super().__init__("::")
        self.editor = editor
        self.input_widget = input_widget
        self.dragging = False
        self.setObjectName("dragHandle")
        self.setFixedWidth(22)
        self.setAlignment(Qt.AlignCenter)
        self.setCursor(Qt.OpenHandCursor)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self.dragging = True
            self.setCursor(Qt.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self.dragging and event.buttons() & Qt.LeftButton:
            global_pos = event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos()
            self.editor.move_dialogue_input_to_position(self.input_widget, global_pos)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self.dragging = False
        self.setCursor(Qt.OpenHandCursor)
        self.editor.renumber_dialogue_placeholders()
        super().mouseReleaseEvent(event)


class ResizableRectItem(QGraphicsRectItem):
    HANDLE_SIZE = 11
    MIN_SIZE = 8

    def __init__(
        self,
        x1: int,
        y1: int,
        width: int,
        height: int,
        notify_changed: Callable[[], None] | None = None,
    ):
        super().__init__(QRectF(0, 0, max(self.MIN_SIZE, width), max(self.MIN_SIZE, height)))
        self.setPos(x1, y1)
        self.notify_changed = notify_changed
        self._resize_handle: str | None = None
        self._hover_handle: str | None = None
        self._press_scene_pos = None
        self._press_pos = None
        self._press_rect = None
        self.setAcceptHoverEvents(True)

    def handle_at(self, pos) -> str | None:
        rect = self.rect()
        size = self.HANDLE_SIZE
        zones = {
            "tl": QRectF(rect.left(), rect.top(), size, size),
            "tr": QRectF(rect.right() - size, rect.top(), size, size),
            "bl": QRectF(rect.left(), rect.bottom() - size, size, size),
            "br": QRectF(rect.right() - size, rect.bottom() - size, size, size),
            "l": QRectF(rect.left(), rect.center().y() - size / 2, size, size),
            "r": QRectF(rect.right() - size, rect.center().y() - size / 2, size, size),
            "t": QRectF(rect.center().x() - size / 2, rect.top(), size, size),
            "b": QRectF(rect.center().x() - size / 2, rect.bottom() - size, size, size),
        }
        for handle, area in zones.items():
            if area.contains(pos):
                return handle
        return None

    def update_cursor(self, handle: str | None) -> None:
        cursors = {
            "tl": Qt.SizeFDiagCursor,
            "br": Qt.SizeFDiagCursor,
            "tr": Qt.SizeBDiagCursor,
            "bl": Qt.SizeBDiagCursor,
            "l": Qt.SizeHorCursor,
            "r": Qt.SizeHorCursor,
            "t": Qt.SizeVerCursor,
            "b": Qt.SizeVerCursor,
        }
        self.setCursor(cursors.get(handle, Qt.SizeAllCursor))

    def hoverMoveEvent(self, event) -> None:
        self._hover_handle = self.handle_at(event.pos())
        self.update_cursor(self._hover_handle)
        self.update()
        super().hoverMoveEvent(event)

    def hoverLeaveEvent(self, event) -> None:
        self._hover_handle = None
        self.unsetCursor()
        self.update()
        super().hoverLeaveEvent(event)

    def mousePressEvent(self, event) -> None:
        handle = self.handle_at(event.pos())
        if event.button() == Qt.LeftButton and handle:
            self._resize_handle = handle
            self._press_scene_pos = event.scenePos()
            self._press_pos = self.pos()
            self._press_rect = self.rect()
            self.setSelected(True)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._resize_handle and self._press_scene_pos is not None and self._press_rect is not None:
            delta = event.scenePos() - self._press_scene_pos
            left = self._press_pos.x()
            top = self._press_pos.y()
            right = left + self._press_rect.width()
            bottom = top + self._press_rect.height()

            if "l" in self._resize_handle:
                left += delta.x()
            if "r" in self._resize_handle:
                right += delta.x()
            if "t" in self._resize_handle:
                top += delta.y()
            if "b" in self._resize_handle:
                bottom += delta.y()

            if right - left < self.MIN_SIZE:
                if "l" in self._resize_handle:
                    left = right - self.MIN_SIZE
                else:
                    right = left + self.MIN_SIZE
            if bottom - top < self.MIN_SIZE:
                if "t" in self._resize_handle:
                    top = bottom - self.MIN_SIZE
                else:
                    bottom = top + self.MIN_SIZE

            self.setPos(left, top)
            self.setRect(0, 0, right - left, bottom - top)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        was_resizing = self._resize_handle is not None
        self._resize_handle = None
        self._press_scene_pos = None
        self._press_pos = None
        self._press_rect = None
        super().mouseReleaseEvent(event)
        if was_resizing and self.notify_changed:
            self.notify_changed()

    def paint(self, painter, option, widget=None) -> None:
        super().paint(painter, option, widget)
        if not (self.isSelected() or self._hover_handle):
            return
        rect = self.rect()
        size = self.HANDLE_SIZE
        painter.setPen(QPen(QColor("#111827"), 1))
        painter.setBrush(QColor("#ffffff"))
        handles = [
            QRectF(rect.left(), rect.top(), size, size),
            QRectF(rect.right() - size, rect.top(), size, size),
            QRectF(rect.left(), rect.bottom() - size, size, size),
            QRectF(rect.right() - size, rect.bottom() - size, size, size),
            QRectF(rect.left(), rect.center().y() - size / 2, size, size),
            QRectF(rect.right() - size, rect.center().y() - size / 2, size, size),
            QRectF(rect.center().x() - size / 2, rect.top(), size, size),
            QRectF(rect.center().x() - size / 2, rect.bottom() - size, size, size),
        ]
        for handle_rect in handles:
            painter.drawRect(handle_rect)


class BBoxCanvas(QGraphicsView):
    boxes_changed = Signal()
    COLORS = ["#ef4444", "#f59e0b", "#22c55e", "#2563eb", "#8b5cf6", "#f97316", "#14b8a6", "#fb923c"]

    def __init__(self):
        super().__init__()
        self.scene_obj = QGraphicsScene(self)
        self.setScene(self.scene_obj)
        self.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        self.setDragMode(QGraphicsView.RubberBandDrag)
        self.setObjectName("canvas")
        self.image_path: Path | None = None
        self.pixmap_item = None
        self.box_items: list[ResizableRectItem] = []
        self._drawing_start = None
        self._temp_rect: QGraphicsRectItem | None = None

    def load(self, image_path: Path | None, boxes: list[dict[str, Any]]) -> None:
        self.scene_obj.clear()
        self.box_items.clear()
        self.image_path = image_path
        if image_path and image_path.exists():
            pixmap = QPixmap(str(image_path))
            self.pixmap_item = self.scene_obj.addPixmap(pixmap)
            self.scene_obj.setSceneRect(QRectF(pixmap.rect()))
        for index, box in enumerate(boxes, start=1):
            self.add_box(box["x1"], box["y1"], box["x2"], box["y2"], index)
        self.fitInView(self.scene_obj.sceneRect(), Qt.KeepAspectRatio)

    def add_box(self, x1: int = 100, y1: int = 100, x2: int = 260, y2: int = 240, index: int | None = None) -> None:
        index = index or len(self.box_items) + 1
        color = QColor(self.COLORS[(index - 1) % len(self.COLORS)])
        item = ResizableRectItem(x1, y1, max(8, x2 - x1), max(8, y2 - y1), self.boxes_changed.emit)
        item.setPen(QPen(color, 4))
        item.setBrush(QColor(255, 255, 255, 40))
        item.setFlags(
            QGraphicsRectItem.ItemIsSelectable
            | QGraphicsRectItem.ItemIsMovable
            | QGraphicsRectItem.ItemSendsGeometryChanges
        )
        item.setData(0, index)
        label = QGraphicsSimpleTextItem(f"{index:02d}", item)
        label.setBrush(QColor("#111827"))
        label.setPos(6, 4)
        self.scene_obj.addItem(item)
        self.box_items.append(item)
        self.renumber()
        self.boxes_changed.emit()

    def mousePressEvent(self, event) -> None:
        clicked = self.itemAt(event.pos())
        clicked_box = clicked
        while clicked_box is not None and clicked_box not in self.box_items:
            clicked_box = clicked_box.parentItem()
        if event.button() == Qt.LeftButton and clicked_box is None:
            self._drawing_start = self.mapToScene(event.pos())
            self._temp_rect = QGraphicsRectItem(QRectF(self._drawing_start, self._drawing_start))
            self._temp_rect.setPen(QPen(QColor("#f97316"), 3, Qt.DashLine))
            self.scene_obj.addItem(self._temp_rect)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drawing_start is not None and self._temp_rect is not None:
            current = self.mapToScene(event.pos())
            rect = QRectF(self._drawing_start, current).normalized()
            self._temp_rect.setRect(rect)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self._drawing_start is not None:
            rect = self._temp_rect.rect().normalized() if self._temp_rect else QRectF()
            if self._temp_rect is not None:
                self.scene_obj.removeItem(self._temp_rect)
            self._drawing_start = None
            self._temp_rect = None
            if rect.width() >= 8 and rect.height() >= 8:
                self.add_box(
                    int(rect.left()),
                    int(rect.top()),
                    int(rect.right()),
                    int(rect.bottom()),
                )
            event.accept()
            return
        super().mouseReleaseEvent(event)
        self.boxes_changed.emit()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key_Delete:
            self.delete_selected()
            event.accept()
            return
        super().keyPressEvent(event)

    def delete_selected(self) -> None:
        for item in list(self.box_items):
            if item.isSelected():
                self.scene_obj.removeItem(item)
                self.box_items.remove(item)
        self.renumber()
        self.boxes_changed.emit()

    def renumber(self) -> None:
        for index, item in enumerate(self.box_items, start=1):
            item.setData(0, index)
            color = QColor(self.COLORS[(index - 1) % len(self.COLORS)])
            item.setPen(QPen(color, 4))
            for child in item.childItems():
                if isinstance(child, QGraphicsSimpleTextItem):
                    child.setText(f"{index:02d}")

    def auto_sort(self) -> None:
        self.box_items.sort(key=lambda item: (item.mapRectToScene(item.rect()).top(), -item.mapRectToScene(item.rect()).left()))
        self.renumber()
        self.boxes_changed.emit()

    def boxes(self) -> list[dict[str, int]]:
        result = []
        for index, item in enumerate(self.box_items, start=1):
            rect = item.mapRectToScene(item.rect())
            x1 = int(round(rect.left()))
            y1 = int(round(rect.top()))
            x2 = int(round(rect.right()))
            y2 = int(round(rect.bottom()))
            result.append(
                {
                    "reading_order": index,
                    "x1": x1,
                    "y1": y1,
                    "x2": x2,
                    "y2": y2,
                    "width": x2 - x1,
                    "height": y2 - y1,
                    "confidence": 1.0,
                    "source": "manual",
                }
            )
        return result


def button(text: str, primary: bool = False, danger: bool = False) -> QPushButton:
    btn = QPushButton(text)
    btn.setCursor(Qt.PointingHandCursor)
    btn.setProperty("running", "false")
    if primary:
        btn.setProperty("kind", "primary")
    elif danger:
        btn.setProperty("kind", "danger")
    else:
        btn.setProperty("kind", "secondary")
    return btn


def card(title: str | None = None) -> tuple[QFrame, QVBoxLayout]:
    frame = QFrame()
    frame.setObjectName("card")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(18, 14, 18, 14)
    layout.setSpacing(10)
    if title:
        label = QLabel(title)
        label.setObjectName("cardTitle")
        layout.addWidget(label)
    return frame, layout


def make_table(headers: list[str]) -> QTableWidget:
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
    table.verticalHeader().setVisible(False)
    table.setAlternatingRowColors(True)
    table.setSelectionBehavior(QTableWidget.SelectRows)
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    return table


class DashboardPage(QWidget):
    def __init__(self, window: "MainWindow"):
        super().__init__()
        self.window = window
        root = QVBoxLayout(self)
        root.setSpacing(14)
        header = QHBoxLayout()
        title = QLabel("Tổng quan dự án")
        title.setObjectName("pageTitle")
        header.addWidget(title)
        self.repo_label = QLabel(rel(PROJECT_ROOT))
        self.repo_label.setObjectName("pathBox")
        header.addWidget(self.repo_label, 1)
        choose = button("Chọn repo")
        refresh = button("Làm mới", primary=True)
        refresh.clicked.connect(window.refresh_state)
        header.addWidget(choose)
        header.addWidget(refresh)
        root.addLayout(header)

        stats = QHBoxLayout()
        self.stat_labels: dict[str, QLabel] = {}
        for key, label, color in (
            ("total", "Tổng số trang", "#2563eb"),
            ("ready", "Detect OK", "#16a34a"),
            ("mismatch", "Count mismatch", "#f97316"),
            ("rendered", "Đã render", "#7c3aed"),
        ):
            frame, layout = card()
            name = QLabel(label)
            value = QLabel("0")
            value.setStyleSheet(f"color:{color}; font-size:34px; font-weight:800;")
            layout.addWidget(name)
            layout.addWidget(value)
            self.stat_labels[key] = value
            stats.addWidget(frame)
        root.addLayout(stats)

        mid = QHBoxLayout()
        quick, quick_layout = card("Thao tác nhanh")
        for label, slot in (
            ("Prepare Clean", window.run_prepare_clean_all),
            ("Run Clean GPT", window.run_clean_all),
            ("Resize Clean", window.run_resize),
            ("Detect All", window.run_detect_all),
            ("Render Ready", window.run_render_all),
            ("Prepare Replace", window.run_prepare_replace_all),
            ("Run Replace GPT", window.run_replace_all),
            ("Mở thư mục Output", lambda: window.open_folder(window.state.output_dir)),
        ):
            b = button(label)
            b.clicked.connect(slot)
            quick_layout.addWidget(b)
        mid.addWidget(quick)

        folders, folders_layout = card("Kiểm tra thư mục")
        self.folder_table = make_table(["Path", "Trạng thái"])
        folders_layout.addWidget(self.folder_table)
        mid.addWidget(folders, 2)
        root.addLayout(mid)

        bottom = QHBoxLayout()
        attention, att_layout = card("Trang cần chú ý")
        self.attention_table = make_table(["Trang", "Trạng thái", "Boxes", "Thoại", "Hành động"])
        att_layout.addWidget(self.attention_table)
        bottom.addWidget(attention)

        logs, logs_layout = card("Log gần đây")
        self.recent_logs = QTextEdit()
        self.recent_logs.setReadOnly(True)
        logs_layout.addWidget(self.recent_logs)
        bottom.addWidget(logs)
        root.addLayout(bottom, 1)

    def refresh(self) -> None:
        pages = self.window.state.pages
        self.stat_labels["total"].setText(str(len(pages)))
        self.stat_labels["ready"].setText(str(sum(1 for p in pages if p.status in ("Payload ready", "Detect OK", "Rendered"))))
        self.stat_labels["mismatch"].setText(str(sum(1 for p in pages if p.status == "Count mismatch")))
        self.stat_labels["rendered"].setText(str(sum(1 for p in pages if p.status == "Rendered")))

        folder_rows = [
            self.window.state.input_dir / "dialogues",
            self.window.state.original_dir,
            self.window.state.clean_dir,
            self.window.state.model_path,
            self.window.state.resized_dir,
            self.window.state.manual_dir,
            self.window.state.rendered_dir,
        ]
        self.folder_table.setRowCount(len(folder_rows))
        for row, path in enumerate(folder_rows):
            ok = path.exists()
            self.folder_table.setItem(row, 0, QTableWidgetItem(rel(path)))
            self.folder_table.setItem(row, 1, QTableWidgetItem("OK" if ok else "Thiếu / Cảnh báo"))

        attention = [p for p in pages if p.status in ("Count mismatch", "Missing clean", "Manual boxes", "Missing original")]
        self.attention_table.setRowCount(len(attention))
        for row, info in enumerate(attention):
            self.attention_table.setItem(row, 0, QTableWidgetItem(f"{info.page:03d}"))
            self.attention_table.setItem(row, 1, QTableWidgetItem(info.status))
            self.attention_table.setItem(row, 2, QTableWidgetItem(str(info.boxes or "-")))
            self.attention_table.setItem(row, 3, QTableWidgetItem(str(len(info.dialogue_lines))))
            self.attention_table.setItem(row, 4, QTableWidgetItem("Sửa box" if info.status == "Count mismatch" else "Kiểm tra"))

        rows = latest_log_lines(self.window.state.log_dir, limit=10)
        self.recent_logs.setPlainText("\n".join(f"{level:<5} {module:<28} {msg}" for _, level, module, msg, _ in rows[-8:]))


class PageManagerPage(QWidget):
    def __init__(self, window: "MainWindow"):
        super().__init__()
        self.window = window
        self.current_page: int | None = None
        root = QVBoxLayout(self)
        header = QHBoxLayout()
        title = QLabel("Quản lý trang")
        title.setObjectName("pageTitle")
        header.addWidget(title)
        sync = button("Đồng bộ")
        sync.clicked.connect(window.refresh_state)
        open_folder = button("Mở thư mục")
        open_folder.clicked.connect(lambda: window.open_folder(window.state.output_dir))
        refresh = button("Làm mới", primary=True)
        refresh.clicked.connect(window.refresh_state)
        header.addWidget(sync)
        header.addWidget(open_folder)
        header.addWidget(refresh)
        root.addLayout(header)

        splitter = QSplitter()
        self.page_list = QListWidget()
        self.page_list.currentItemChanged.connect(self.on_page_selected)
        list_card, list_layout = card("Danh sách trang")
        list_layout.addWidget(self.page_list)
        splitter.addWidget(list_card)

        viewer_card, viewer_layout = card()
        self.tabs = QTabWidget()
        self.image_tabs: dict[str, ImagePreview] = {}
        for name in ("Original", "Clean resized", "Detected boxes", "Clean boxes", "Replace boxes", "Manual preview", "Rendered", "Replaced"):
            view = ImagePreview()
            self.image_tabs[name] = view
            self.tabs.addTab(view, name)
        viewer_layout.addWidget(self.tabs)
        splitter.addWidget(viewer_card)

        info_card, info_layout = card("Thông tin trang")
        self.info_text = QLabel()
        self.info_text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.dialogue_text = QTextEdit()
        self.dialogue_text.setReadOnly(True)
        info_layout.addWidget(self.info_text)
        info_layout.addWidget(QLabel("Thoại của trang"))
        info_layout.addWidget(self.dialogue_text, 1)
        for label, slot in (
            ("Sửa box", self.go_box_editor),
            ("Prepare clean", self.prepare_clean_current),
            ("Run clean", self.clean_current),
            ("Detect lại", self.detect_current),
            ("Tạo payload", self.detect_current),
            ("Render trang", self.render_current),
            ("Prepare replace", self.prepare_replace_current),
            ("Run replace", self.replace_current),
            ("Mở thư mục debug", lambda: window.open_folder(window.state.debug_dir)),
        ):
            b = button(label, primary=(label == "Sửa box"))
            b.clicked.connect(slot)
            info_layout.addWidget(b)
        splitter.addWidget(info_card)
        splitter.setSizes([250, 540, 330])
        root.addWidget(splitter, 1)

        log_card, log_layout = card("Chi tiết kiểm tra")
        self.detail_table = make_table(["Thời gian", "Loại", "Thông tin", "Liên quan", "Trạng thái"])
        log_layout.addWidget(self.detail_table)
        root.addWidget(log_card)

    def refresh(self) -> None:
        self.page_list.clear()
        for info in self.window.state.pages:
            item = QListWidgetItem(f"{info.page:03d}.png    {info.status}")
            item.setData(Qt.UserRole, info.page)
            self.page_list.addItem(item)
        if self.page_list.count() and self.current_page is None:
            self.page_list.setCurrentRow(0)
        elif self.current_page is not None:
            for i in range(self.page_list.count()):
                if self.page_list.item(i).data(Qt.UserRole) == self.current_page:
                    self.page_list.setCurrentRow(i)
                    break
        self.fill_logs()

    def fill_logs(self) -> None:
        rows = latest_log_lines(self.window.state.log_dir, limit=20)
        self.detail_table.setRowCount(len(rows))
        for row, values in enumerate(rows):
            for col, value in enumerate(values):
                self.detail_table.setItem(row, col, QTableWidgetItem(value))

    def on_page_selected(self, current: QListWidgetItem | None) -> None:
        if current is None:
            return
        self.current_page = int(current.data(Qt.UserRole))
        info = self.window.state.page(self.current_page)
        if not info:
            return
        self.image_tabs["Original"].load_path(info.original)
        self.image_tabs["Clean resized"].load_path(info.resized)
        self.image_tabs["Detected boxes"].load_path(info.debug_box)
        self.image_tabs["Clean boxes"].load_path(info.clean_debug_box)
        self.image_tabs["Replace boxes"].load_path(info.replace_debug_box)
        self.image_tabs["Manual preview"].load_path(info.manual_preview)
        self.image_tabs["Rendered"].load_path(info.rendered)
        self.image_tabs["Replaced"].load_path(info.replaced)
        self.info_text.setText(
            f"Page: {info.page:03d}\n"
            f"Original: {'OK' if info.original else 'Missing'}\n"
            f"Clean resized: {'OK' if info.resized else 'Missing'}\n"
            f"Output JSON: {'OK' if info.json_payload else 'Missing'}\n"
            f"Clean JSON: {'OK' if info.clean_json_payload else 'Missing'}\n"
            f"Replace JSON: {'OK' if info.replace_json_payload else 'Missing'}\n"
            f"Rendered: {'OK' if info.rendered else 'Missing'}\n"
            f"Replaced: {'OK' if info.replaced else 'Missing'}\n"
            f"Trạng thái: {info.status}\n"
            f"Boxes: {info.boxes or '-'} | Dialogue lines: {len(info.dialogue_lines)}"
        )
        lines = [f"{i}. {text}" for i, text in enumerate(info.dialogue_lines, start=1)]
        if info.status == "Count mismatch":
            lines.append("\nSố box không khớp số dòng thoại. Cần sửa tay.")
        self.dialogue_text.setPlainText("\n".join(lines))

    def go_box_editor(self) -> None:
        if self.current_page is not None:
            self.window.show_box_editor(self.current_page)

    def detect_current(self) -> None:
        if self.current_page is not None:
            page = f"{self.current_page}"
            self.window.run_script(["dialogue_pipeline.py", "--start-page", page, "--end-page", page, "--append-logs"])

    def prepare_clean_current(self) -> None:
        if self.current_page is not None:
            page = f"{self.current_page}"
            self.window.run_script(["dialogue_pipeline.py", "--workflow", "clean", "--start-page", page, "--end-page", page, "--append-logs"])

    def clean_current(self) -> None:
        if self.current_page is not None:
            page = f"{self.current_page}"
            self.window.run_script(["render_with_gpt_browser.py", "--workflow", "clean", "--start-page", page, "--end-page", page, "--force", "--append-log"])

    def render_current(self) -> None:
        if self.current_page is not None:
            page = f"{self.current_page}"
            self.window.run_script(["render_with_gpt_browser.py", "--start-page", page, "--end-page", page, "--append-log"])

    def prepare_replace_current(self) -> None:
        if self.current_page is not None:
            page = f"{self.current_page}"
            self.window.run_script(["dialogue_pipeline.py", "--workflow", "replace", "--start-page", page, "--end-page", page, "--append-logs"])

    def replace_current(self) -> None:
        if self.current_page is not None:
            page = f"{self.current_page}"
            self.window.run_script(["render_with_gpt_browser.py", "--workflow", "replace", "--start-page", page, "--end-page", page, "--append-log"])


class BoxEditorPage(QWidget):
    def __init__(self, window: "MainWindow"):
        super().__init__()
        self.window = window
        self.current_page: int | None = None
        root = QVBoxLayout(self)
        header = QHBoxLayout()
        title = QLabel("Sửa Box")
        title.setObjectName("pageTitle")
        header.addWidget(title)
        for label, slot, primary in (
            ("Tải box", self.load_current, False),
            ("Xem preview", self.preview_current, False),
            ("Lưu thay đổi", self.save_current, True),
        ):
            b = button(label, primary=primary)
            b.clicked.connect(slot)
            header.addWidget(b)
        root.addLayout(header)

        controls = QHBoxLayout()
        self.page_combo = QComboBox()
        self.page_combo.currentIndexChanged.connect(self.combo_changed)
        self.detected_label = Badge("Detect OK")
        self.dialogue_label = Badge("Payload ready")
        controls.addWidget(QLabel("Page"))
        controls.addWidget(self.page_combo)
        controls.addWidget(QLabel("Chế độ"))
        mode = QComboBox()
        mode.addItems(["Manual edit", "Review only"])
        controls.addWidget(mode)
        controls.addStretch(1)
        controls.addWidget(self.detected_label)
        controls.addWidget(self.dialogue_label)
        root.addLayout(controls)

        splitter = QSplitter()
        left, left_layout = card("Danh sách box")
        self.box_list = QListWidget()
        left_layout.addWidget(self.box_list)
        add_btn = button("Thêm box")
        add_btn.clicked.connect(lambda: (self.canvas.add_box(), self.update_box_list()))
        del_btn = button("Xóa box", danger=True)
        del_btn.clicked.connect(lambda: (self.canvas.delete_selected(), self.update_box_list()))
        sort_btn = button("Auto sort")
        sort_btn.clicked.connect(lambda: (self.canvas.auto_sort(), self.update_box_list()))
        left_layout.addWidget(add_btn)
        left_layout.addWidget(del_btn)
        left_layout.addWidget(sort_btn)
        left_layout.addWidget(QLabel("Thứ tự đọc: right-to-left, top-to-bottom"))
        splitter.addWidget(left)

        center, center_layout = card()
        self.canvas = BBoxCanvas()
        self.canvas.boxes_changed.connect(self.update_box_list)
        center_layout.addWidget(self.canvas)
        splitter.addWidget(center)

        right, right_layout = card("Ghép thoại")
        self.box_props = QLabel("Chọn box để xem thuộc tính.")
        self.dialogue_list = DialogueListWidget()
        self.dialogue_list.setObjectName("dialogueList")
        self.dialogue_list.setMinimumWidth(430)
        self.dialogue_list.setMinimumHeight(420)
        self.dialogue_list.setDragEnabled(False)
        self.dialogue_list.setAcceptDrops(False)
        self.dialogue_list.setDropIndicatorShown(False)
        self.dialogue_list.setDragDropMode(QAbstractItemView.NoDragDrop)
        dialogue_actions = QHBoxLayout()
        add_line = button("Thêm thoại")
        add_line.clicked.connect(lambda: self.add_dialogue_input(""))
        remove_line = button("Xóa dòng cuối", danger=True)
        remove_line.clicked.connect(self.remove_dialogue_input)
        sort_dialogue = button("Lưu sắp xếp")
        sort_dialogue.clicked.connect(self.sort_dialogues_by_order)
        save_dialogue = button("Lưu thoại", primary=True)
        save_dialogue.clicked.connect(self.save_dialogues_and_rebuild_current)
        dialogue_actions.addWidget(add_line)
        dialogue_actions.addWidget(remove_line)
        dialogue_actions.addWidget(sort_dialogue)
        dialogue_actions.addWidget(save_dialogue)
        right_layout.addWidget(self.box_props)
        right_layout.addLayout(dialogue_actions)
        right_layout.addWidget(self.dialogue_list, 1)
        for label, slot in (
            ("Sắp xếp lại", lambda: (self.canvas.auto_sort(), self.update_box_list())),
            ("Kiểm tra khớp", self.check_match),
            ("Tạo preview", self.preview_current),
            ("Detect lại", self.detect_current),
            ("Mở manual_boxes", lambda: window.open_folder(window.state.manual_dir)),
        ):
            b = button(label)
            b.clicked.connect(slot)
            right_layout.addWidget(b)
        splitter.addWidget(right)
        splitter.setSizes([240, 700, 520])
        root.addWidget(splitter, 1)

        history, hist_layout = card("Lịch sử chỉnh sửa")
        self.history_table = make_table(["Thời gian", "Hành động", "Chi tiết", "Người dùng"])
        hist_layout.addWidget(self.history_table)
        root.addWidget(history)

    def refresh(self) -> None:
        self.page_combo.blockSignals(True)
        current = self.current_page
        self.page_combo.clear()
        for info in self.window.state.pages:
            self.page_combo.addItem(f"Page {info.page:03d}", info.page)
        self.page_combo.blockSignals(False)
        if current is not None:
            self.set_page(current)

    def set_page(self, page: int) -> None:
        self.current_page = page
        for i in range(self.page_combo.count()):
            if self.page_combo.itemData(i) == page:
                self.page_combo.setCurrentIndex(i)
                break
        self.load_current()

    def combo_changed(self) -> None:
        page = self.page_combo.currentData()
        if page is not None:
            self.current_page = int(page)
            self.load_current()

    def load_boxes(self, info: PageInfo) -> list[dict[str, Any]]:
        source = info.manual or info.json_payload or info.detect_debug
        data = read_json(source) if source else None
        items: list[Any] | None = None
        if isinstance(data, dict):
            items = data.get("boxes") or data.get("items") or data.get("sorted_boxes")
        elif isinstance(data, list):
            items = data
        boxes = []
        if isinstance(items, list):
            for item in items:
                if not isinstance(item, dict):
                    continue
                bbox = item.get("bbox")
                if isinstance(bbox, list) and len(bbox) == 4:
                    x1, y1, x2, y2 = bbox
                else:
                    x1, y1, x2, y2 = item.get("x1"), item.get("y1"), item.get("x2"), item.get("y2")
                if None not in (x1, y1, x2, y2):
                    boxes.append({"x1": int(x1), "y1": int(y1), "x2": int(x2), "y2": int(y2)})
        return boxes

    def clear_dialogue_inputs(self) -> None:
        self.dialogue_list.clear()

    def dialogue_input_for_item(self, item: QListWidgetItem) -> DialogueLineEdit | None:
        widget = self.dialogue_list.itemWidget(item)
        return widget.findChild(DialogueLineEdit) if widget is not None else None

    def dialogue_order_for_item(self, item: QListWidgetItem) -> QSpinBox | None:
        widget = self.dialogue_list.itemWidget(item)
        return widget.findChild(QSpinBox) if widget is not None else None

    def dialogue_input_at(self, row: int) -> DialogueLineEdit | None:
        item = self.dialogue_list.item(row)
        return self.dialogue_input_for_item(item) if item else None

    def dialogue_order_at(self, row: int) -> QSpinBox | None:
        item = self.dialogue_list.item(row)
        return self.dialogue_order_for_item(item) if item else None

    def dialogue_row_for_input(self, input_widget: QLineEdit) -> int:
        for row_index in range(self.dialogue_list.count()):
            if self.dialogue_input_at(row_index) is input_widget:
                return row_index
        return -1

    def move_dialogue_row(self, source_row: int, target_row: int) -> None:
        if source_row < 0 or target_row < 0 or source_row == target_row:
            return
        source_item = self.dialogue_list.item(source_row)
        if source_item is None:
            return
        row_widget = self.dialogue_list.itemWidget(source_item)
        self.dialogue_list.removeItemWidget(source_item)
        item = self.dialogue_list.takeItem(source_row)
        target_row = max(0, min(target_row, self.dialogue_list.count()))
        self.dialogue_list.insertItem(target_row, item)
        if row_widget is not None:
            self.dialogue_list.setItemWidget(item, row_widget)
        self.dialogue_list.setCurrentRow(target_row)
        self.renumber_dialogue_placeholders()

    def move_dialogue_input_to_position(self, input_widget: QLineEdit, global_pos) -> None:
        source_row = self.dialogue_row_for_input(input_widget)
        viewport_pos = self.dialogue_list.viewport().mapFromGlobal(global_pos)
        target_item = self.dialogue_list.itemAt(viewport_pos)
        target_row = self.dialogue_list.row(target_item) if target_item is not None else -1
        self.move_dialogue_row(source_row, target_row)

    def add_dialogue_input(self, text: str = "", focus: bool = True, row_index: int | None = None) -> DialogueLineEdit:
        row = QFrame()
        row.setObjectName("dialogueRow")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(8)
        order_input = QSpinBox()
        order_input.setObjectName("orderInput")
        order_input.setRange(1, 999)
        order_input.setAlignment(Qt.AlignCenter)
        order_input.setFixedWidth(96)
        order_input.setMinimumHeight(42)
        order_input.setValue((row_index + 1) if row_index is not None else self.dialogue_list.count() + 1)
        input_widget = DialogueLineEdit(text)
        input_widget.setObjectName("dialogueInput")
        input_widget.setMinimumHeight(38)
        input_widget.textChanged.connect(self.sync_dialogue_badge)
        input_widget.textChanged.connect(self.update_box_list)
        input_widget.split_requested.connect(self.split_dialogue_input)
        remove = button("X", danger=True)
        remove.setFixedWidth(38)
        remove.clicked.connect(lambda checked=False, widget=input_widget: self.remove_dialogue_input(widget))
        layout.addWidget(order_input)
        layout.addWidget(input_widget, 1)
        layout.addWidget(remove)
        item = QListWidgetItem()
        item.setSizeHint(row.sizeHint())
        item.setFlags(Qt.ItemIsSelectable | Qt.ItemIsEnabled)
        if row_index is None or row_index >= self.dialogue_list.count():
            self.dialogue_list.addItem(item)
        else:
            self.dialogue_list.insertItem(max(0, row_index), item)
        self.dialogue_list.setItemWidget(item, row)
        self.renumber_dialogue_placeholders()
        self.sync_dialogue_badge()
        if focus:
            input_widget.setFocus()
        return input_widget

    def remove_dialogue_input(self, input_widget: QLineEdit | None = None) -> None:
        if self.dialogue_list.count() == 0:
            return
        target_row = self.dialogue_list.count() - 1
        if input_widget is not None:
            for row_index in range(self.dialogue_list.count()):
                if self.dialogue_input_at(row_index) is input_widget:
                    target_row = row_index
                    break
        self.dialogue_list.takeItem(target_row)
        self.renumber_dialogue_placeholders()
        self.sync_dialogue_badge()

    def split_dialogue_input(self, input_widget: DialogueLineEdit) -> None:
        for row_index in range(self.dialogue_list.count()):
            if self.dialogue_input_at(row_index) is not input_widget:
                continue
            cursor = input_widget.cursorPosition()
            text = input_widget.text()
            input_widget.setText(text[:cursor])
            new_input = self.add_dialogue_input(text[cursor:].lstrip(), focus=True, row_index=row_index + 1)
            new_input.setCursorPosition(0)
            return

    def sort_dialogues_by_order(self) -> None:
        rows: list[tuple[int, int, str]] = []
        for row_index in range(self.dialogue_list.count()):
            input_widget = self.dialogue_input_at(row_index)
            order_widget = self.dialogue_order_at(row_index)
            if input_widget is None:
                continue
            order_value = order_widget.value() if order_widget is not None else row_index + 1
            rows.append((order_value, row_index, input_widget.text()))

        rows.sort(key=lambda item: (item[0], item[1]))
        self.set_dialogue_inputs([text for _, _, text in rows])
        saved = self.save_dialogues_current(show_message=False)
        self.update_box_list()
        message = "Đã sắp xếp và lưu thoại" if saved else "Đã sắp xếp, nhưng chưa lưu được file thoại"
        self.window.statusBar().showMessage(message, 7000)
        if saved:
            self.rebuild_type_payload_current()

    def set_dialogue_inputs(self, lines: list[str]) -> None:
        self.clear_dialogue_inputs()
        for line in lines:
            self.add_dialogue_input(line, focus=False)
        if not lines:
            self.add_dialogue_input("", focus=False)
        self.renumber_dialogue_placeholders()
        self.sync_dialogue_badge()

    def renumber_dialogue_placeholders(self) -> None:
        for row_index in range(self.dialogue_list.count()):
            input_widget = self.dialogue_input_at(row_index)
            order_widget = self.dialogue_order_at(row_index)
            if input_widget is not None:
                input_widget.setPlaceholderText(f"Thoại ứng với box {row_index + 1:02d}")
            if order_widget is not None:
                order_widget.setValue(row_index + 1)
        self.sync_dialogue_badge()

    def dialogue_lines_from_inputs(self) -> list[str]:
        lines: list[str] = []
        for row_index in range(self.dialogue_list.count()):
            input_widget = self.dialogue_input_at(row_index)
            if input_widget is None:
                continue
            text = input_widget.text().strip()
            if text:
                lines.append(text)
        return lines

    def sync_dialogue_badge(self) -> None:
        self.dialogue_label.setText(f"Dialogue: {len(self.dialogue_lines_from_inputs())}")

    def save_dialogues_current(self, show_message: bool = True) -> bool:
        if self.current_page is None:
            return False
        lines = self.dialogue_lines_from_inputs()
        try:
            write_dialogue_page(self.window.state.dialogue_file, self.current_page, lines)
        except OSError as exc:
            self.window.log_gui("ERROR", f"Could not save dialogues for page {self.current_page:03d}: {exc}")
            message = f"Không lưu được {rel(self.window.state.dialogue_file)}\n{exc}"
            if show_message:
                QMessageBox.critical(self, "Không lưu được thoại", message)
            else:
                self.window.statusBar().showMessage(message, 9000)
            return False
        self.window.log_gui("INFO", f"Saved dialogues for page {self.current_page:03d}")
        self.window.state.scan()
        self.sync_dialogue_badge()
        if show_message:
            QMessageBox.information(
                self,
                "Đã lưu thoại",
                f"Đã cập nhật {rel(self.window.state.dialogue_file)}",
            )
        return True

    def rebuild_type_payload_current(self) -> None:
        if self.current_page is None:
            return
        page = str(self.current_page)
        self.window.run_script(["dialogue_pipeline.py", "--start-page", page, "--end-page", page, "--append-logs"])

    def save_dialogues_and_rebuild_current(self) -> None:
        if self.save_dialogues_current(show_message=False):
            self.window.statusBar().showMessage("Đã lưu thoại. Đang rebuild payload render...", 9000)
            self.rebuild_type_payload_current()

    def load_current(self) -> None:
        if self.current_page is None:
            return
        info = self.window.state.page(self.current_page)
        if not info:
            return
        boxes = self.load_boxes(info)
        self.canvas.load(info.original, boxes)
        self.detected_label.setText(f"Detected: {info.boxes or 0}")
        self.dialogue_label.setText(f"Dialogue: {len(info.dialogue_lines)}")
        self.set_dialogue_inputs(info.dialogue_lines)
        self.update_box_list()

    def update_box_list(self) -> None:
        self.box_list.clear()
        dialogue_lines = self.dialogue_lines_from_inputs()
        for index, box in enumerate(self.canvas.boxes(), start=1):
            dialogue_text = dialogue_lines[index - 1] if index <= len(dialogue_lines) else "Chưa có thoại"
            snippet = dialogue_text if len(dialogue_text) <= 48 else dialogue_text[:45] + "..."
            self.box_list.addItem(
                f"Box {index:02d} / Thoại {index:02d}    x:{box['x1']} y:{box['y1']} "
                f"w:{box['width']} h:{box['height']}    {snippet}"
            )

    def save_current(self, rebuild_payload: bool = True) -> bool:
        if self.current_page is None:
            return False
        info = self.window.state.page(self.current_page)
        if not info or not info.original:
            return False
        self.save_dialogues_current(show_message=False)
        boxes = self.canvas.boxes()
        manual_path = self.window.state.manual_dir / f"{self.current_page:03d}.json"
        manual_path.parent.mkdir(parents=True, exist_ok=True)
        image = QPixmap(str(info.original))
        payload = {
            "page": self.current_page,
            "image": rel(info.original),
            "image_width": image.width(),
            "image_height": image.height(),
            "reading_order": READING_ORDER,
            "source": "gui_manual",
            "boxes": boxes,
        }
        manual_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        self.window.log_gui("INFO", f"Saved manual boxes for page {self.current_page:03d}")
        self.window.refresh_state()
        if rebuild_payload:
            page = str(self.current_page)
            self.window.statusBar().showMessage(
                f"Đã lưu {rel(manual_path)}. Đang rebuild payload render...",
                9000,
            )
            self.window.run_script(["dialogue_pipeline.py", "--start-page", page, "--end-page", page, "--append-logs"])
        else:
            QMessageBox.information(self, "Đã lưu", f"Đã lưu {rel(manual_path)}")
        return True

    def preview_current(self) -> None:
        if self.current_page is None:
            return
        if not self.save_current(rebuild_payload=False):
            return
        self.window.run_script(["manual_box_editor.py", "preview", "--page", str(self.current_page)])

    def detect_current(self) -> None:
        if self.current_page is None:
            return
        page = str(self.current_page)
        self.window.run_script(["dialogue_pipeline.py", "--start-page", page, "--end-page", page, "--append-logs"])

    def check_match(self) -> None:
        if self.current_page is None:
            return
        boxes = len(self.canvas.boxes())
        lines = len(self.dialogue_lines_from_inputs())
        QMessageBox.information(self, "Kiểm tra khớp", f"Boxes: {boxes}\nDialogue lines: {lines}\n{'Khớp' if boxes == lines else 'Chưa khớp'}")


class RenderPage(QWidget):
    def __init__(self, window: "MainWindow"):
        super().__init__()
        self.window = window
        self.current_page: int | None = None
        root = QVBoxLayout(self)
        header = QHBoxLayout()
        title = QLabel("Render GPT")
        title.setObjectName("pageTitle")
        header.addWidget(title)
        sync = button("Đồng bộ")
        sync.clicked.connect(window.refresh_state)
        self.workflow_combo = QComboBox()
        self.workflow_combo.addItems(["Clean", "Type", "Replace"])
        self.workflow_combo.currentIndexChanged.connect(self.refresh)
        bulk = button("Render hàng loạt", primary=True)
        bulk.clicked.connect(self.render_all_current_workflow)
        header.addWidget(sync)
        header.addWidget(QLabel("Workflow"))
        header.addWidget(self.workflow_combo)
        open_btn = button("Mở output")
        open_btn.clicked.connect(self.open_current_output)
        header.addWidget(open_btn)
        header.addWidget(bulk)
        root.addLayout(header)

        splitter = QSplitter()
        left, left_layout = card("Hàng đợi render")
        self.queue = QListWidget()
        self.queue.currentItemChanged.connect(self.select_page)
        left_layout.addWidget(self.queue)
        splitter.addWidget(left)

        mid, mid_layout = card()
        self.tabs = QTabWidget()
        self.prompt = QTextEdit()
        self.prompt.setReadOnly(True)
        self.preview = ImagePreview()
        self.rendered = ImagePreview()
        self.tabs.addTab(self.prompt, "Prompt")
        self.tabs.addTab(self.preview, "Preview")
        self.tabs.addTab(self.rendered, "Rendered")
        mid_layout.addWidget(self.tabs)
        splitter.addWidget(mid)

        right, right_layout = card("Thông tin job")
        self.job_info = QLabel()
        self.job_info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        right_layout.addWidget(self.job_info)
        render_btn = button("Render trang", primary=True)
        render_btn.clicked.connect(self.render_current)
        retry_btn = button("Retry")
        retry_btn.clicked.connect(self.render_current_force)
        open_out = button("Mở output")
        open_out.clicked.connect(lambda: window.open_folder(window.state.rendered_dir))
        open_log = button("Mở log render")
        open_log.clicked.connect(lambda: window.open_folder(window.state.log_dir))
        for b in (render_btn, retry_btn, open_out, open_log):
            right_layout.addWidget(b)
        splitter.addWidget(right)
        splitter.setSizes([280, 650, 330])
        root.addWidget(splitter, 1)

        history, h_layout = card("Lịch sử render")
        self.render_log = make_table(["Thời gian", "Loại", "Thông tin", "Liên quan", "Trạng thái"])
        h_layout.addWidget(self.render_log)
        root.addWidget(history)

    def current_workflow(self) -> str:
        return self.workflow_combo.currentText().lower()

    def output_dir_for_workflow(self) -> Path:
        workflow = self.current_workflow()
        if workflow == "clean":
            return self.window.state.clean_dir
        if workflow == "replace":
            return self.window.state.replaced_dir
        return self.window.state.rendered_dir

    def page_ready_for_workflow(self, info: PageInfo) -> bool:
        workflow = self.current_workflow()
        if workflow == "clean":
            return bool(info.clean_json_payload or info.clean or info.manual)
        if workflow == "replace":
            return bool(info.replace_json_payload or info.replaced or info.manual)
        return bool(info.json_payload or info.rendered or info.manual)

    def prompt_for_workflow(self, info: PageInfo) -> Path | None:
        workflow = self.current_workflow()
        if workflow == "clean":
            return info.clean_prompt
        if workflow == "replace":
            return info.replace_prompt
        return info.prompt

    def source_image_for_workflow(self, info: PageInfo) -> Path | None:
        workflow = self.current_workflow()
        if workflow in ("clean", "replace"):
            return info.original
        return info.resized

    def rendered_image_for_workflow(self, info: PageInfo) -> Path | None:
        workflow = self.current_workflow()
        if workflow == "clean":
            return info.clean
        if workflow == "replace":
            return info.replaced
        return info.rendered

    def json_for_workflow(self, info: PageInfo) -> Path | None:
        workflow = self.current_workflow()
        if workflow == "clean":
            return info.clean_json_payload
        if workflow == "replace":
            return info.replace_json_payload
        return info.json_payload

    def run_render_workflow(self, force: bool = False, page: int | None = None) -> None:
        workflow = self.current_workflow()
        args = ["render_with_gpt_browser.py"]
        if workflow != "type":
            args.extend(["--workflow", workflow])
        if page is not None:
            page_text = str(page)
            args.extend(["--start-page", page_text, "--end-page", page_text])
        if force:
            args.append("--force")
        args.append("--append-log")
        self.window.run_script(args)

    def render_all_current_workflow(self) -> None:
        self.run_render_workflow(force=self.current_workflow() == "clean")

    def open_current_output(self) -> None:
        self.window.open_folder(self.output_dir_for_workflow())

    def refresh(self) -> None:
        self.queue.clear()
        for info in self.window.state.pages:
            if self.page_ready_for_workflow(info):
                if self.json_for_workflow(info):
                    status = "Ready"
                elif self.rendered_image_for_workflow(info):
                    status = "Rendered"
                else:
                    status = "Needs rebuild"
                item = QListWidgetItem(f"{info.page:03d}.png    {status}")
                item.setData(Qt.UserRole, info.page)
                self.queue.addItem(item)
        if self.queue.count():
            self.queue.setCurrentRow(0)
        rows = latest_log_lines(self.window.state.log_dir, limit=20)
        self.render_log.setRowCount(len(rows))
        for row, values in enumerate(rows):
            for col, value in enumerate(values):
                self.render_log.setItem(row, col, QTableWidgetItem(value))

    def select_page(self, current: QListWidgetItem | None) -> None:
        if current is None:
            return
        self.current_page = int(current.data(Qt.UserRole))
        info = self.window.state.page(self.current_page)
        if not info:
            return
        self.preview.load_path(self.source_image_for_workflow(info))
        self.rendered.load_path(self.rendered_image_for_workflow(info))
        prompt_path = self.prompt_for_workflow(info)
        self.prompt.setPlainText(prompt_path.read_text(encoding="utf-8", errors="replace") if prompt_path else "")
        json_path = self.json_for_workflow(info)
        source_path = self.source_image_for_workflow(info)
        output_path = self.rendered_image_for_workflow(info)
        self.job_info.setText(
            f"Page: {info.page:03d}\n"
            f"Workflow: {self.workflow_combo.currentText()}\n"
            f"JSON payload: {'OK' if json_path else 'Missing'}\n"
            f"Prompt file: {'OK' if prompt_path else 'Missing'}\n"
            f"Source image: {'OK' if source_path else 'Missing'}\n"
            f"Output file: {'OK' if output_path else 'Chưa có'}\n"
            f"Trạng thái chung: {info.status}"
        )

    def render_current(self) -> None:
        if self.current_page is not None:
            self.run_render_workflow(page=self.current_page)

    def render_current_force(self) -> None:
        if self.current_page is not None:
            self.run_render_workflow(force=True, page=self.current_page)


class LogsSettingsPage(QWidget):
    def __init__(self, window: "MainWindow"):
        super().__init__()
        self.window = window
        root = QVBoxLayout(self)
        header = QHBoxLayout()
        title = QLabel("Log & Cài đặt")
        title.setObjectName("pageTitle")
        header.addWidget(title)
        refresh = button("Đồng bộ")
        refresh.clicked.connect(window.refresh_state)
        open_folder = button("Mở thư mục")
        open_folder.clicked.connect(lambda: window.open_folder(window.state.log_dir))
        save = button("Lưu cài đặt", primary=True)
        save.clicked.connect(self.save_config)
        header.addWidget(refresh)
        header.addWidget(open_folder)
        header.addWidget(save)
        root.addLayout(header)

        top = QHBoxLayout()
        config, c_layout = card("Cấu hình hệ thống")
        self.config_table = make_table(["Tên", "Giá trị"])
        c_layout.addWidget(self.config_table)
        top.addWidget(config)
        check, ch_layout = card("Kiểm tra hệ thống")
        self.check_table = make_table(["Path", "Trạng thái"])
        ch_layout.addWidget(self.check_table)
        top.addWidget(check)
        root.addLayout(top)

        logs, l_layout = card("Nhật ký hệ thống")
        self.log_table = make_table(["Thời gian", "Loại", "Module", "Thông tin", "Trạng thái"])
        l_layout.addWidget(self.log_table)
        root.addWidget(logs, 1)

    def refresh(self) -> None:
        rows = [
            ("Python executable", str(self.window.python_exe())),
            ("YOLO model", rel(self.window.state.model_path)),
            ("Dialogue file", rel(self.window.state.dialogue_file)),
            ("Project root", str(PROJECT_ROOT)),
            ("Chrome debug profile", rel(self.window.state.debug_dir / "chrome_debug_profile")),
            ("Browser data", rel(self.window.state.debug_dir / "browser_data")),
            ("Reading order", "right-to-left, top-to-bottom"),
            ("Render mode", "Browser render"),
        ]
        self.config_table.setRowCount(len(rows))
        for row, (name, value) in enumerate(rows):
            self.config_table.setItem(row, 0, QTableWidgetItem(name))
            self.config_table.setItem(row, 1, QTableWidgetItem(value))

        checks = [
            self.window.python_exe(),
            self.window.state.model_path,
            self.window.state.dialogue_file,
            self.window.state.debug_dir / "chrome_debug_profile",
            self.window.state.debug_dir / "browser_data",
            self.window.state.rendered_dir,
            self.window.state.log_dir,
        ]
        self.check_table.setRowCount(len(checks))
        for row, path in enumerate(checks):
            path = Path(path)
            self.check_table.setItem(row, 0, QTableWidgetItem(rel(path)))
            self.check_table.setItem(row, 1, QTableWidgetItem("OK" if path.exists() else "Thiếu / Cảnh báo"))

        log_rows = latest_log_lines(self.window.state.log_dir, limit=80)
        self.log_table.setRowCount(len(log_rows))
        for row, values in enumerate(log_rows):
            for col, value in enumerate(values):
                self.log_table.setItem(row, col, QTableWidgetItem(value))

    def save_config(self) -> None:
        path = self.window.state.log_dir / "gui_config.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "project_root": str(PROJECT_ROOT),
            "python_executable": str(self.window.python_exe()),
            "yolo_model": rel(self.window.state.model_path),
            "dialogue_file": rel(self.window.state.dialogue_file),
            "chrome_debug_profile": rel(self.window.state.debug_dir / "chrome_debug_profile"),
            "browser_data": rel(self.window.state.debug_dir / "browser_data"),
            "reading_order": "right-to-left, top-to-bottom",
            "render_mode": "browser_render",
            "quality": "high",
        }
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        QMessageBox.information(self, "Đã lưu", f"Đã lưu {rel(path)}")


class MainWindow(QMainWindow):
    NAV = [
        ("Tổng quan", "dashboard"),
        ("Quản lý trang", "pages"),
        ("Sửa Box", "boxes"),
        ("Render GPT", "render"),
        ("Log & Cài đặt", "settings"),
    ]

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Comic Dialogue Pipeline")
        self.resize(1500, 880)
        self.state = ProjectState(PROJECT_ROOT)
        self.process: QProcess | None = None
        self.active_button: QPushButton | None = None
        self.active_button_text = ""

        central = QWidget()
        layout = QHBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.sidebar = self.build_sidebar()
        layout.addWidget(self.sidebar)

        self.stack = QStackedWidget()
        self.dashboard_page = DashboardPage(self)
        self.page_manager = PageManagerPage(self)
        self.box_editor = BoxEditorPage(self)
        self.render_page = RenderPage(self)
        self.settings_page = LogsSettingsPage(self)
        for page in (self.dashboard_page, self.page_manager, self.box_editor, self.render_page, self.settings_page):
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setWidget(page)
            self.stack.addWidget(scroll)
        layout.addWidget(self.stack, 1)
        self.setCentralWidget(central)
        self.process_notice = QLabel("")
        self.process_notice.setObjectName("processNotice")
        self.process_notice.hide()
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setFixedWidth(150)
        self.progress_bar.hide()
        self.statusBar().addPermanentWidget(self.process_notice)
        self.statusBar().addPermanentWidget(self.progress_bar)
        self.statusBar().showMessage("Sẵn sàng")
        self.refresh_state()

    def build_sidebar(self) -> QFrame:
        frame = QFrame()
        frame.setObjectName("sidebar")
        frame.setFixedWidth(260)
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(18, 26, 18, 24)
        logo = QLabel("Comic\nDialogue Pipeline")
        logo.setObjectName("logo")
        layout.addWidget(logo)
        layout.addSpacing(28)
        self.nav_buttons: list[QPushButton] = []
        for index, (label, _) in enumerate(self.NAV):
            b = QPushButton(label)
            b.setCursor(Qt.PointingHandCursor)
            b.setCheckable(True)
            b.clicked.connect(lambda checked=False, i=index: self.set_page(i))
            b.setObjectName("navButton")
            layout.addWidget(b)
            self.nav_buttons.append(b)
        layout.addStretch(1)
        user = QLabel("AD   Admin\nLocal User")
        user.setObjectName("userBlock")
        layout.addWidget(user)
        version = QLabel("Phiên bản 1.2.0")
        version.setObjectName("version")
        layout.addWidget(version)
        self.nav_buttons[0].setChecked(True)
        return frame

    def set_page(self, index: int) -> None:
        for i, btn in enumerate(self.nav_buttons):
            btn.setChecked(i == index)
        self.stack.setCurrentIndex(index)

    def show_box_editor(self, page: int) -> None:
        self.set_page(2)
        self.box_editor.set_page(page)

    def python_exe(self) -> Path:
        candidate = PROJECT_ROOT / "venv" / "Scripts" / "python.exe"
        return candidate if candidate.exists() else Path(sys.executable)

    def refresh_state(self) -> None:
        self.state.scan()
        for page in (self.dashboard_page, self.page_manager, self.box_editor, self.render_page, self.settings_page):
            page.refresh()
        self.statusBar().showMessage(f"Đã đồng bộ {len(self.state.pages)} trang")

    def repolish_button(self, btn: QPushButton) -> None:
        btn.style().unpolish(btn)
        btn.style().polish(btn)
        btn.update()

    def set_active_process_button(self, btn: QPushButton | None) -> None:
        self.clear_active_process_button()
        if btn is None:
            return
        self.active_button = btn
        self.active_button_text = btn.text()
        btn.setText("Đang chạy...")
        btn.setEnabled(False)
        btn.setProperty("running", "true")
        self.repolish_button(btn)

    def clear_active_process_button(self) -> None:
        if self.active_button is None:
            return
        self.active_button.setText(self.active_button_text)
        self.active_button.setEnabled(True)
        self.active_button.setProperty("running", "false")
        self.repolish_button(self.active_button)
        self.active_button = None
        self.active_button_text = ""

    def focused_button(self) -> QPushButton | None:
        widget = QApplication.focusWidget()
        return widget if isinstance(widget, QPushButton) else None

    def process_started(self, command_text: str) -> None:
        self.process_notice.setText(f"Bắt đầu tiến trình: {command_text}")
        self.process_notice.show()
        self.progress_bar.show()
        self.statusBar().showMessage(f"Bắt đầu tiến trình: {command_text}", 7000)

    def process_error(self, error) -> None:
        self.log_gui("ERROR", f"Process error: {error}")
        self.process_notice.setText("Không khởi động được tiến trình")
        self.progress_bar.hide()
        self.clear_active_process_button()
        self.statusBar().showMessage("Không khởi động được tiến trình", 9000)

    def run_script(self, args: list[str]) -> None:
        if self.process and self.process.state() != QProcess.NotRunning:
            QMessageBox.warning(self, "Đang chạy", "Một tiến trình khác đang chạy.")
            return
        command_text = " ".join(args)
        self.set_active_process_button(self.focused_button())
        self.process_notice.setText(f"Chuẩn bị chạy: {command_text}")
        self.process_notice.show()
        self.progress_bar.show()
        self.log_gui("INFO", "Run: " + command_text)
        self.process = QProcess(self)
        self.process.setProgram(str(self.python_exe()))
        self.process.setArguments(args)
        self.process.setWorkingDirectory(str(PROJECT_ROOT))
        self.process.setProcessChannelMode(QProcess.MergedChannels)
        self.process.readyReadStandardOutput.connect(self.read_process_output)
        self.process.started.connect(lambda: self.process_started(command_text))
        self.process.errorOccurred.connect(self.process_error)
        self.process.finished.connect(self.process_finished)
        self.process.start()
        self.statusBar().showMessage("Chuẩn bị chạy: " + command_text, 7000)

    def read_process_output(self) -> None:
        if not self.process:
            return
        text = bytes(self.process.readAllStandardOutput()).decode("utf-8", errors="replace").strip()
        if text:
            self.log_gui("INFO", text)
            self.statusBar().showMessage(text.splitlines()[-1][:180])

    def process_finished(self, exit_code: int, _exit_status) -> None:
        self.log_gui("INFO" if exit_code == 0 else "ERROR", f"Process finished with code {exit_code}")
        self.progress_bar.hide()
        self.process_notice.hide()
        self.clear_active_process_button()
        self.refresh_state()
        message = "Tiến trình hoàn tất" if exit_code == 0 else f"Tiến trình lỗi, code {exit_code}"
        self.statusBar().showMessage(message, 9000)

    def run_resize(self) -> None:
        self.run_script(["resize_clean_pages.py"])

    def run_prepare_clean_all(self) -> None:
        self.run_script(["dialogue_pipeline.py", "--workflow", "clean"])

    def run_clean_all(self) -> None:
        self.run_script(["render_with_gpt_browser.py", "--workflow", "clean", "--force"])

    def run_detect_all(self) -> None:
        self.run_script(["dialogue_pipeline.py"])

    def run_render_all(self) -> None:
        self.run_script(["render_with_gpt_browser.py"])

    def run_prepare_replace_all(self) -> None:
        self.run_script(["dialogue_pipeline.py", "--workflow", "replace"])

    def run_replace_all(self) -> None:
        self.run_script(["render_with_gpt_browser.py", "--workflow", "replace"])

    def open_folder(self, path: Path) -> None:
        path.mkdir(parents=True, exist_ok=True)
        if sys.platform.startswith("win"):
            os.startfile(path)  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", str(path)])

    def log_gui(self, level: str, message: str) -> None:
        self.state.log_dir.mkdir(parents=True, exist_ok=True)
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        line = f"[{now}] [{level}] [GUI] {message}\n"
        with (self.state.log_dir / "gui.log").open("a", encoding="utf-8") as handle:
            handle.write(line)
        event = {"time": now, "level": level, "module": "GUI", "message": message}
        with (self.state.log_dir / "gui_events.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(event, ensure_ascii=False) + "\n")


STYLE = """
* {
  font-family: "Segoe UI", "Arial";
  font-size: 14px;
  color: #111827;
}
QMainWindow, QWidget {
  background: #f7f8fa;
}
#sidebar {
  background: #ffffff;
  border-right: 1px solid #e5e7eb;
}
#logo {
  color: #1455f5;
  font-size: 23px;
  font-weight: 800;
  padding: 12px 8px;
}
#navButton {
  text-align: left;
  border: 0;
  border-radius: 0;
  padding: 14px 18px;
  margin: 3px 0;
  background: transparent;
  color: #111827;
  font-weight: 600;
}
#navButton:checked {
  background: #eef4ff;
  color: #1455f5;
  border-left: 4px solid #1455f5;
}
#userBlock {
  background: #ffffff;
  border: 1px solid #e5e7eb;
  border-radius: 8px;
  padding: 16px;
  font-weight: 700;
}
#version {
  color: #6b7280;
  padding: 10px;
}
#pageTitle {
  font-size: 28px;
  font-weight: 800;
}
#card {
  background: #ffffff;
  border: 1px solid #e5e7eb;
  border-radius: 8px;
}
#cardTitle {
  font-size: 16px;
  font-weight: 800;
}
#pathBox {
  background: #ffffff;
  border: 1px solid #d1d5db;
  border-radius: 6px;
  padding: 9px 12px;
  color: #374151;
}
#imagePreview, #canvas {
  background: #ffffff;
  border: 1px solid #e5e7eb;
  border-radius: 6px;
}
#dialogueRow {
  background: #f8fafc;
  border: 1px solid #e5e7eb;
  border-radius: 8px;
}
#dragHandle {
  color: #64748b;
  font-weight: bold;
  background: #eef2f7;
  border: 1px solid #d1d5db;
  border-radius: 5px;
}
#dialogueInput {
  background: #ffffff;
  border: 1px solid #cbd5e1;
  border-radius: 6px;
  padding: 9px 10px;
}
#orderInput {
  background: #ffffff;
  border: 2px solid #94a3b8;
  border-radius: 6px;
  padding: 6px 8px;
  color: #0f172a;
  font-size: 18px;
  font-weight: 800;
  selection-background-color: #dbeafe;
}
#orderInput::up-button, #orderInput::down-button {
  width: 18px;
}
QPushButton {
  border-radius: 6px;
  padding: 10px 18px;
  font-weight: 700;
}
QPushButton:hover {
  border: 1px solid #1455f5;
}
QPushButton:pressed {
  padding-top: 11px;
  padding-bottom: 9px;
  background: #dbeafe;
}
QPushButton[kind="primary"] {
  background: #1455f5;
  color: #ffffff;
  border: 1px solid #1455f5;
}
QPushButton[kind="primary"]:hover {
  background: #0f46d9;
}
QPushButton[kind="secondary"] {
  background: #ffffff;
  color: #1455f5;
  border: 1px solid #93b4ff;
}
QPushButton[kind="secondary"]:hover {
  background: #eef4ff;
}
QPushButton[kind="danger"] {
  background: #ffffff;
  color: #dc2626;
  border: 1px solid #fecaca;
}
QPushButton[kind="danger"]:hover {
  background: #fff1f2;
}
QPushButton[running="true"] {
  background: #0f766e;
  color: #ffffff;
  border: 1px solid #0f766e;
}
QPushButton:disabled {
  background: #e5e7eb;
  color: #6b7280;
  border: 1px solid #d1d5db;
}
QPushButton[running="true"]:disabled {
  background: #0f766e;
  color: #ffffff;
  border: 1px solid #0f766e;
}
#processNotice {
  background: #ecfeff;
  color: #0f766e;
  border: 1px solid #99f6e4;
  border-radius: 6px;
  padding: 5px 10px;
  font-weight: bold;
}
QProgressBar {
  background: #ffffff;
  border: 1px solid #99f6e4;
  border-radius: 5px;
  height: 10px;
}
QProgressBar::chunk {
  background: #0f766e;
  border-radius: 4px;
}
QLineEdit, QTextEdit, QComboBox, QSpinBox {
  background: #ffffff;
  border: 1px solid #d1d5db;
  border-radius: 6px;
  padding: 8px;
}
QTableWidget {
  background: #ffffff;
  border: 1px solid #e5e7eb;
  border-radius: 6px;
  gridline-color: #e5e7eb;
}
QHeaderView::section {
  background: #f9fafb;
  border: 0;
  border-bottom: 1px solid #e5e7eb;
  padding: 7px;
  font-weight: 700;
}
QListWidget {
  background: #ffffff;
  border: 1px solid #e5e7eb;
  border-radius: 6px;
}
QListWidget::item {
  padding: 10px;
  border-bottom: 1px solid #f1f5f9;
}
QListWidget::item:selected {
  background: #eef4ff;
  color: #1455f5;
  border: 1px solid #93b4ff;
}
QTabBar::tab {
  padding: 9px 18px;
}
QTabBar::tab:selected {
  color: #1455f5;
  border-bottom: 3px solid #1455f5;
}
"""


def main() -> int:
    app = QApplication(sys.argv)
    app.setStyleSheet(STYLE)
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())

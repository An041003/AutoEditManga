"""
Upload prepared clean pages and dialogue payloads to ChatGPT through Chrome.

This is the render step after dialogue_pipeline.py has produced page JSON files.
It reuses the browser/CDP helpers from auto_edit_gpt.py, but sends:
  - clean image: output/resized_clean_pages/NNN.jpg
  - prompt:      generated from output/json/NNN.json

Rendered images are saved into output/rendered_pages/.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

from playwright.sync_api import sync_playwright

from auto_edit_gpt import (
    CHATGPT_URL,
    DEBUG_PORT,
    download_generated_image,
    launch_chrome_with_debug,
    wait_for_response_complete,
)
from dialogue_pipeline import (
    build_clean_prompt,
    build_render_prompt,
    build_replace_prompt,
    find_image_for_page,
    main as dialogue_pipeline_main,
)


sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def page_number_from_json(path: Path) -> int | None:
    if not path.stem.isdigit():
        return None
    return int(path.stem)


def select_json_files(
    json_dir: Path,
    start_page: int | None,
    end_page: int | None,
    max_pages: int | None,
) -> list[Path]:
    json_files = []
    for path in sorted(json_dir.glob("*.json")):
        page_number = page_number_from_json(path)
        if page_number is None:
            continue
        if start_page is not None and page_number < start_page:
            continue
        if end_page is not None and page_number > end_page:
            continue
        json_files.append(path)
        if max_pages is not None and len(json_files) >= max_pages:
            break
    return json_files


def load_page_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def rendered_output_exists(output_dir: Path, page_number: int, source_path: Path | None = None) -> bool:
    for suffix in (".png", ".jpg", ".jpeg", ".webp"):
        output_path = output_dir / f"{page_number:03d}{suffix}"
        if not output_path.exists():
            continue
        if source_path is not None and source_path.exists():
            return output_path.stat().st_mtime >= source_path.stat().st_mtime
        return True
    return False


def write_jsonl(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, ensure_ascii=False) + "\n")


def normalize_clean_output(output_dir: Path, page_number: int, source_image: Path) -> Path | None:
    desired = output_dir / source_image.name
    candidates = [
        output_dir / f"{page_number:03d}.png",
        output_dir / f"{page_number:03d}.jpg",
        output_dir / f"{page_number:03d}.jpeg",
        output_dir / f"{page_number:03d}.webp",
    ]
    existing = next((path for path in candidates if path.exists()), None)
    if existing is None:
        return desired if desired.exists() else None
    if existing.resolve() == desired.resolve():
        return desired

    try:
        from PIL import Image

        with Image.open(existing) as image:
            clean = image.convert("RGB")
            save_kwargs: dict[str, Any] = {}
            if desired.suffix.lower() in (".jpg", ".jpeg"):
                save_kwargs.update({"quality": 95, "subsampling": 0, "optimize": True})
            clean.save(desired, **save_kwargs)
        return desired
    except Exception:
        return existing


def build_chatgpt_prompt(page_json: dict[str, Any]) -> str:
    workflow = page_json.get("workflow")
    if workflow == "clean":
        base_prompt = build_clean_prompt(page_json)
    elif workflow == "replace":
        base_prompt = build_replace_prompt(page_json)
    else:
        base_prompt = build_render_prompt(page_json)
    no_bubble_guard = ""
    if workflow != "clean":
        no_bubble_guard = (
            "\n\nNHẮC LẠI YÊU CẦU QUAN TRỌNG NHẤT: "
            "đây là tác vụ overlay chữ, không phải vẽ lại truyện. "
            "Tuyệt đối không thêm bong bóng thoại, khung thoại, ô trắng, nền trắng, "
            "viền, shape, panel hoặc vùng nền mới. Nếu vị trí bbox không có khung sẵn, "
            "hãy viết chữ trực tiếp lên nền truyện tại đúng bbox đó."
        )
    return (
        base_prompt
        + no_bubble_guard
        + "\nHãy tạo và trả về ảnh trang truyện đã hoàn thiện. "
        "Không chỉ mô tả bằng chữ."
    )


def upload_file_to_chatgpt(page, image_path: Path) -> bool:
    uploaded = False

    try:
        file_inputs = page.locator('input[type="file"]')
        if file_inputs.count() > 0:
            file_inputs.first.set_input_files(str(image_path))
            uploaded = True
            print("   Upload qua file input")
    except Exception as exc:
        print(f"   File input chưa dùng được: {exc}")

    if not uploaded:
        try:
            attach_selectors = [
                'button[aria-label="Attach files"]',
                'button[aria-label="Đính kèm tệp"]',
                '[data-testid="composer-attach-button"]',
                'button[aria-label="Attach"]',
            ]
            for selector in attach_selectors:
                button = page.locator(selector)
                if button.count() > 0:
                    button.first.click(timeout=5000)
                    time.sleep(1)
                    break

            upload_selectors = [
                "text=Upload from computer",
                "text=Tải lên từ máy tính",
                '[data-testid="upload-from-computer"]',
            ]
            for selector in upload_selectors:
                option = page.locator(selector)
                if option.count() > 0:
                    with page.expect_file_chooser(timeout=10000) as file_chooser_info:
                        option.first.click()
                    file_chooser_info.value.set_files(str(image_path))
                    uploaded = True
                    print("   Upload qua file chooser")
                    break

            if not uploaded:
                file_inputs = page.locator('input[type="file"]')
                if file_inputs.count() > 0:
                    file_inputs.first.set_input_files(str(image_path))
                    uploaded = True
                    print("   Upload qua file input sau khi mở menu")
        except Exception as exc:
            print(f"   Attach/upload menu không dùng được: {exc}")

    return uploaded


def insert_prompt_text(page, prompt: str) -> bool:
    try:
        page.locator("#prompt-textarea").wait_for(state="attached", timeout=30000)
    except Exception as exc:
        print(f"   Không tìm thấy prompt box: {exc}")
        return False

    inserted = page.evaluate(
        """
        (prompt) => {
            const el = document.querySelector('#prompt-textarea');
            if (!el) return false;
            el.focus();

            const selection = window.getSelection();
            const range = document.createRange();
            range.selectNodeContents(el);
            range.deleteContents();
            selection.removeAllRanges();
            selection.addRange(range);

            const ok = document.execCommand('insertText', false, prompt);
            if (!ok || !el.textContent || el.textContent.trim().length === 0) {
                el.textContent = prompt;
            }
            el.dispatchEvent(new InputEvent('input', {
                bubbles: true,
                inputType: 'insertText',
                data: prompt,
            }));
            return true;
        }
        """,
        prompt,
    )
    return bool(inserted)


def click_send_button(page) -> bool:
    selectors = [
        '[data-testid="send-button"]',
        'button[aria-label="Send prompt"]',
        'button[aria-label="Gửi tin nhắn"]',
        'button[aria-label="Send message"]',
    ]

    deadline = time.time() + 30
    while time.time() < deadline:
        for selector in selectors:
            locator = page.locator(selector)
            if locator.count() == 0:
                continue
            handle = locator.last.element_handle(timeout=2000)
            if handle is None:
                continue
            disabled = page.evaluate(
                """
                (el) => el.disabled
                    || el.getAttribute('aria-disabled') === 'true'
                    || el.closest('[aria-disabled="true"]') !== null
                """,
                handle,
            )
            if disabled:
                continue
            page.evaluate("(el) => el.click()", handle)
            return True
        time.sleep(1)

    try:
        page.keyboard.press("Control+Enter")
        return True
    except Exception:
        return False


def upload_image_and_prompt_to_chatgpt(page, image_path: Path, prompt: str) -> bool:
    print(f"\nUpload ảnh: {image_path.name}")
    if not upload_file_to_chatgpt(page, image_path):
        print("   Không upload được ảnh")
        return False

    print("   Đợi ảnh upload...")
    time.sleep(5)

    print("   Nhập prompt...")
    if not insert_prompt_text(page, prompt):
        print("   Không nhập được prompt")
        return False

    time.sleep(1)
    print("   Gửi prompt...")
    if not click_send_button(page):
        print("   Không bấm được nút gửi")
        return False

    print("   Đã gửi prompt")
    return True


def open_new_chat(page) -> bool:
    try:
        page.goto(CHATGPT_URL, timeout=30000)
        time.sleep(3)
        print("   Đã mở chat mới")
        return True
    except Exception as exc:
        print(f"   Không mở được chat mới: {exc}")
        return False


def connect_and_get_page(playwright):
    print(f"\nĐang kết nối Playwright vào Chrome port {DEBUG_PORT}...")
    browser = playwright.chromium.connect_over_cdp(f"http://localhost:{DEBUG_PORT}")
    contexts = browser.contexts
    if contexts:
        pages = contexts[0].pages
        page = pages[0] if pages else contexts[0].new_page()
    else:
        context = browser.new_context()
        page = context.new_page()

    try:
        page.goto(CHATGPT_URL, timeout=30000)
        time.sleep(3)
    except Exception:
        pass

    print("Đã kết nối Chrome.")
    return browser, page


def get_active_page(browser):
    for context in browser.contexts:
        for page in context.pages:
            try:
                page.title()
                return page
            except Exception:
                continue
    if browser.contexts:
        page = browser.contexts[0].new_page()
        page.goto(CHATGPT_URL, timeout=30000)
        return page
    return None


def process_page(
    page,
    json_path: Path,
    clean_dir: Path,
    output_dir: Path,
    timeout_minutes: int,
    new_chat_each_page: bool,
) -> dict[str, Any]:
    page_json = load_page_json(json_path)
    page_number = int(page_json["page"])
    workflow = page_json.get("workflow", "type")
    clean_image = find_image_for_page(clean_dir, page_number)

    if clean_image is None:
        return {
            "page": page_number,
            "workflow": workflow,
            "status": "skipped",
            "reason": "missing_clean_image",
            "json": str(json_path),
            "clean_dir": str(clean_dir),
        }

    if new_chat_each_page:
        open_new_chat(page)

    prompt = build_chatgpt_prompt(page_json)
    print(f"\n[{page_number:03d}] Upload clean image: {clean_image}")

    if not upload_image_and_prompt_to_chatgpt(page, clean_image, prompt):
        return {
            "page": page_number,
            "status": "failed",
            "reason": "upload_failed",
            "json": str(json_path),
            "clean_image": str(clean_image),
        }

    if not wait_for_response_complete(page, timeout_minutes=timeout_minutes):
        return {
            "page": page_number,
            "status": "failed",
            "reason": "response_timeout",
            "json": str(json_path),
            "clean_image": str(clean_image),
        }

    output_name = clean_image.name if workflow == "clean" else f"{page_number:03d}.png"
    if not download_generated_image(page, output_name, str(output_dir)):
        return {
            "page": page_number,
            "status": "failed",
            "reason": "download_failed",
            "json": str(json_path),
            "clean_image": str(clean_image),
        }

    output_path = output_dir / output_name
    if workflow == "clean":
        output_path = normalize_clean_output(output_dir, page_number, clean_image) or output_path

    return {
        "page": page_number,
        "workflow": workflow,
        "status": "rendered",
        "json": str(json_path),
        "clean_image": str(clean_image),
        "output": str(output_path),
    }


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Render prepared manga pages through ChatGPT in Chrome."
    )
    parser.add_argument("--workflow", choices=("type", "clean", "replace"), default="type")
    parser.add_argument("--json-dir", default=Path("output") / "json", type=Path)
    parser.add_argument(
        "--clean-dir",
        default=Path("output") / "resized_clean_pages",
        type=Path,
    )
    parser.add_argument(
        "--output-dir",
        default=Path("output") / "rendered_pages",
        type=Path,
    )
    parser.add_argument(
        "--log-file",
        default=Path("debug") / "logs" / "gpt_render_pages.jsonl",
        type=Path,
    )
    parser.add_argument("--start-page", type=int)
    parser.add_argument("--end-page", type=int)
    parser.add_argument("--max-pages", type=int)
    parser.add_argument("--timeout-minutes", default=8, type=int)
    parser.add_argument("--wait-seconds", default=8, type=int)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--append-log", action="store_true")
    parser.add_argument(
        "--same-chat",
        action="store_true",
        help="Deprecated compatibility flag. Current chat is the default.",
    )
    parser.add_argument(
        "--new-chat-each-page",
        action="store_true",
        help="Open a new ChatGPT conversation for each page.",
    )
    parser.add_argument(
        "--manual-confirm",
        action="store_true",
        help="Wait for ENTER after Chrome opens, like auto_edit_gpt.py.",
    )
    return parser.parse_args(argv)


def apply_workflow_defaults(args: argparse.Namespace) -> argparse.Namespace:
    default_json = Path("output") / "json"
    default_clean = Path("output") / "resized_clean_pages"
    default_output = Path("output") / "rendered_pages"
    default_log = Path("debug") / "logs" / "gpt_render_pages.jsonl"

    if args.workflow == "clean":
        if args.json_dir == default_json:
            args.json_dir = Path("output") / "clean_json"
        if args.clean_dir == default_clean:
            args.clean_dir = Path("input") / "original_pages"
        if args.output_dir == default_output:
            args.output_dir = Path("input") / "clean_pages"
        if args.log_file == default_log:
            args.log_file = Path("debug") / "logs" / "gpt_clean_pages.jsonl"
    elif args.workflow == "replace":
        if args.json_dir == default_json:
            args.json_dir = Path("output") / "replace_json"
        if args.clean_dir == default_clean:
            args.clean_dir = Path("input") / "original_pages"
        if args.output_dir == default_output:
            args.output_dir = Path("output") / "replaced_pages"
        if args.log_file == default_log:
            args.log_file = Path("debug") / "logs" / "gpt_replace_pages.jsonl"
    return args


def page_in_selected_range(
    page_number: int,
    start_page: int | None,
    end_page: int | None,
) -> bool:
    if start_page is not None and page_number < start_page:
        return False
    if end_page is not None and page_number > end_page:
        return False
    return True


def rebuild_stale_manual_payloads(args: argparse.Namespace) -> None:
    manual_dir = Path("debug") / "manual_boxes"
    if not manual_dir.exists():
        return

    stale_pages: list[int] = []
    for manual_path in sorted(manual_dir.glob("*.json")):
        page_number = page_number_from_json(manual_path)
        if page_number is None:
            continue
        if not page_in_selected_range(page_number, args.start_page, args.end_page):
            continue
        json_path = args.json_dir / f"{page_number:03d}.json"
        if not json_path.exists() or manual_path.stat().st_mtime > json_path.stat().st_mtime:
            stale_pages.append(page_number)

    if not stale_pages:
        return

    print("Manual boxes moi hon payload hoac thieu payload. Dang rebuild:")
    for page_number in stale_pages:
        print(f"  - {page_number:03d}")
        result = dialogue_pipeline_main(
            [
                "--workflow",
                args.workflow,
                "--start-page",
                str(page_number),
                "--end-page",
                str(page_number),
                "--append-logs",
            ]
        )
        if result != 0:
            print(f"  ! Khong rebuild duoc page {page_number:03d}; render se bo qua neu van thieu JSON.")


def main(argv: list[str] | None = None) -> int:
    args = apply_workflow_defaults(parse_args(argv or sys.argv[1:]))
    args.output_dir.mkdir(parents=True, exist_ok=True)
    args.log_file.parent.mkdir(parents=True, exist_ok=True)
    if not args.append_log:
        args.log_file.write_text("", encoding="utf-8")

    rebuild_stale_manual_payloads(args)

    json_files = select_json_files(
        args.json_dir,
        start_page=args.start_page,
        end_page=args.end_page,
        max_pages=args.max_pages,
    )
    if not json_files:
        print(f"Không tìm thấy JSON payload trong {args.json_dir}")
        return 2

    remaining = []
    for json_path in json_files:
        page_number = page_number_from_json(json_path)
        if page_number is None:
            continue
        if not args.force and rendered_output_exists(args.output_dir, page_number, json_path):
            print(f"{page_number:03d}: đã có output mới hơn payload, bỏ qua. Dùng --force để render lại.")
            continue
        remaining.append(json_path)

    if not remaining:
        print("Không còn trang nào cần render.")
        return 0

    print(f"Sẽ render {len(remaining)} trang:")
    for path in remaining:
        print(f"  - {path.name}")

    launch_chrome_with_debug(DEBUG_PORT)

    if args.manual_confirm:
        input("\nChrome đã mở. Đăng nhập ChatGPT nếu cần, rồi nhấn ENTER để bắt đầu...")
    else:
        print(f"Đợi {args.wait_seconds}s để Chrome/ChatGPT sẵn sàng...")
        time.sleep(args.wait_seconds)

    success_count = 0
    fail_count = 0

    with sync_playwright() as playwright:
        browser, page = connect_and_get_page(playwright)

        for index, json_path in enumerate(remaining, start=1):
            page_number = page_number_from_json(json_path) or index
            print("\n" + "=" * 60)
            print(f"[{index}/{len(remaining)}] Render page {page_number:03d}")
            print("=" * 60)

            try:
                page.title()
            except Exception:
                active_page = get_active_page(browser)
                if active_page is None:
                    browser, page = connect_and_get_page(playwright)
                else:
                    page = active_page

            try:
                result = process_page(
                    page=page,
                    json_path=json_path,
                    clean_dir=args.clean_dir,
                    output_dir=args.output_dir,
                    timeout_minutes=args.timeout_minutes,
                    new_chat_each_page=args.new_chat_each_page,
                )
            except Exception as exc:
                result = {
                    "page": page_number,
                    "status": "failed",
                    "reason": "exception",
                    "error": str(exc),
                    "json": str(json_path),
                }

            write_jsonl(args.log_file, result)
            if result["status"] == "rendered":
                success_count += 1
                print(f"Page {page_number:03d}: rendered")
            else:
                fail_count += 1
                print(f"Page {page_number:03d}: {result['status']} - {result.get('reason')}")

            if index < len(remaining):
                time.sleep(3)

    print("\nHoàn thành.")
    print(f"Thành công: {success_count}/{len(remaining)}")
    print(f"Thất bại: {fail_count}/{len(remaining)}")
    print(f"Output: {args.output_dir}")
    print(f"Log: {args.log_file}")
    return 0 if fail_count == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

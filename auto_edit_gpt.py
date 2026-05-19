"""
Auto Edit GPT - Tự động upload ảnh lên ChatGPT để xóa text trong khung thoại manga.
Sử dụng Playwright kết nối vào Chrome thật qua CDP để bypass bot detection.

CÁCH DÙNG:
1. Đóng tất cả cửa sổ Chrome đang mở
2. Chạy script này - nó sẽ tự mở Chrome với remote debugging
3. Đăng nhập ChatGPT trong Chrome
4. Quay lại terminal nhấn ENTER để bắt đầu
"""

import os
import sys
import time
import glob
import subprocess
from pathlib import Path
from playwright.sync_api import sync_playwright

# Fix Unicode encoding on Windows console
sys.stdout.reconfigure(encoding='utf-8', errors='replace')
sys.stderr.reconfigure(encoding='utf-8', errors='replace')

# === CẤU HÌNH ===
PROJECT_ROOT = Path(__file__).resolve().parent
IMAGE_FOLDER = str(PROJECT_ROOT / "input" / "original_pages")
OUTPUT_FOLDER = str(PROJECT_ROOT / "input" / "clean_pages")
START_FROM = 21  # Bắt đầu từ ảnh số 15
CHATGPT_URL = "https://chatgpt.com/"
DEBUG_PORT = 9222

PROMPT_TEXT = """Xóa hết thoại của ảnh này, chỉ giữ lại khung thoại bằng cách tô khung thoại bằng màu của khung thoại đó
Đảm bảo giữ nguyên màu sắc của khung thoại giống như nguyên bản, cũng như hình dạng và vị trí của khung thoại.
Toàn bộ chữ trong tất cả các khung thoại đều phải bị xóa hoàn toàn.
Không thêm bất kì chi tiết nào khác.
Không thay đổi nhân vật, nền, bố cục, màu sắc tổng thể hoặc các chi tiết khác ngoài việc xóa chữ.
Kết quả cuối cùng phải là ảnh giống nguyên bản nhưng toàn bộ khung thoại đều trống."""


def find_chrome():
    """Tìm đường dẫn Chrome trên Windows."""
    possible_paths = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
    ]
    for path in possible_paths:
        if os.path.exists(path):
            return path
    return None


def launch_chrome_with_debug(port=9222):
    """Mở Chrome thật với remote debugging port."""
    chrome_path = find_chrome()
    if not chrome_path:
        print("❌ Không tìm thấy Chrome! Vui lòng cài Chrome.")
        sys.exit(1)

    # Dùng profile riêng để không xung đột với Chrome đang mở
    user_data_dir = os.path.join(os.path.dirname(__file__), "debug", "chrome_debug_profile")
    os.makedirs(user_data_dir, exist_ok=True)

    print(f"🌐 Đang mở Chrome thật với debugging port {port}...")
    print(f"   Chrome: {chrome_path}")
    print(f"   Profile: {user_data_dir}")

    cmd = [
        chrome_path,
        f"--remote-debugging-port={port}",
        f"--user-data-dir={user_data_dir}",
        "--no-first-run",
        "--no-default-browser-check",
        CHATGPT_URL,
    ]

    # Mở Chrome ở background
    process = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(5)
    return process


def get_image_files(folder, start_from):
    """Lấy danh sách ảnh từ folder, bắt đầu từ số chỉ định."""
    all_images = sorted(glob.glob(os.path.join(folder, "[0-9][0-9][0-9].jpg")))
    filtered = []
    for img in all_images:
        basename = os.path.basename(img)
        num = int(basename.split(".")[0])
        if num >= start_from:
            filtered.append(img)
    return filtered


def wait_for_login(page):
    """Đợi người dùng xác nhận sẵn sàng."""
    print("\n" + "=" * 60)
    print("🌐 Chrome đã mở ChatGPT.")
    print("=" * 60)
    input("\n>>> Nhấn ENTER để bắt đầu xử lý ảnh...")


def upload_image_and_prompt(page, image_path, prompt):
    """Upload ảnh và gửi prompt tới ChatGPT."""
    img_name = os.path.basename(image_path)
    print(f"\n📤 Đang upload ảnh: {img_name}")

    uploaded = False

    # Cách 1: Tìm input[type=file] trực tiếp (có thể hidden)
    try:
        file_inputs = page.locator('input[type="file"]')
        if file_inputs.count() > 0:
            # Dùng input đầu tiên
            file_inputs.first.set_input_files(image_path)
            uploaded = True
            print("   ✅ Upload qua file input")
    except Exception as e:
        print(f"   ⚠️ File input không khả dụng: {e}")

    # Cách 2: Click nút attach rồi chọn file
    if not uploaded:
        try:
            # Tìm nút attach
            attach_selectors = [
                'button[aria-label="Attach files"]',
                'button[aria-label="Đính kèm tệp"]',
                '[data-testid="composer-attach-button"]',
                'button[aria-label="Attach"]',
            ]
            for selector in attach_selectors:
                btn = page.locator(selector)
                if btn.count() > 0:
                    btn.first.click()
                    time.sleep(1)
                    break

            # Tìm "Upload from computer" option
            upload_selectors = [
                'text=Upload from computer',
                'text=Tải lên từ máy tính',
                '[data-testid="upload-from-computer"]',
            ]
            for selector in upload_selectors:
                opt = page.locator(selector)
                if opt.count() > 0:
                    with page.expect_file_chooser(timeout=10000) as fc_info:
                        opt.first.click()
                    fc = fc_info.value
                    fc.set_files(image_path)
                    uploaded = True
                    print("   ✅ Upload qua file chooser")
                    break

            if not uploaded:
                # Có thể menu đã mở nhưng không tìm thấy option, thử tìm lại file input
                file_inputs = page.locator('input[type="file"]')
                if file_inputs.count() > 0:
                    file_inputs.first.set_input_files(image_path)
                    uploaded = True
                    print("   ✅ Upload qua file input (sau khi mở menu)")
        except Exception as e:
            print(f"   ⚠️ Attach button không khả dụng: {e}")

    if not uploaded:
        print(f"   ❌ Không thể upload ảnh {img_name}")
        return False

    # Đợi ảnh upload xong
    print("   ⏳ Đợi ảnh upload...")
    time.sleep(5)

    # Nhập prompt vào contenteditable div
    print("   📝 Đang nhập prompt...")
    prompt_box = page.locator('#prompt-textarea')
    prompt_box.click()
    time.sleep(0.5)

    # Dùng keyboard type vì fill() có thể không hoạt động với contenteditable
    # Nhưng type quá chậm, thử fill trước
    try:
        prompt_box.fill(prompt)
    except Exception:
        # Fallback: paste từ clipboard
        page.evaluate(f"""
            const el = document.querySelector('#prompt-textarea');
            if (el) {{
                el.focus();
                document.execCommand('insertText', false, {repr(prompt)});
            }}
        """)
    time.sleep(1)

    # Gửi prompt
    print("   📨 Đang gửi...")
    send_btn = page.locator('[data-testid="send-button"]')
    if send_btn.count() > 0 and send_btn.is_enabled():
        send_btn.click()
    else:
        # Thử Ctrl+Enter
        prompt_box.press("Control+Enter")
        time.sleep(0.5)
        # Thử Enter
        send_btn2 = page.locator('[data-testid="send-button"]')
        if send_btn2.count() > 0:
            send_btn2.click()
        else:
            prompt_box.press("Enter")

    print("   ✅ Đã gửi prompt!")
    return True


def wait_for_response_complete(page, timeout_minutes=5):
    """Đợi GPT xử lý xong (nút stop biến mất)."""
    start_time = time.time()
    print(f"   ⏳ Đợi GPT xử lý (tối đa {timeout_minutes} phút)...")

    # Đợi nút stop xuất hiện trước (GPT bắt đầu xử lý)
    time.sleep(5)

    while True:
        elapsed = time.time() - start_time
        if elapsed > timeout_minutes * 60:
            print(f"   ⏰ Timeout sau {timeout_minutes} phút!")
            return False

        # Khi GPT đang xử lý, nút stop hiện
        stop_btn = page.locator('[data-testid="stop-button"]')
        if stop_btn.count() == 0:
            # Double check sau 3 giây
            time.sleep(3)
            stop_btn2 = page.locator('[data-testid="stop-button"]')
            if stop_btn2.count() == 0:
                print("   ✅ GPT đã phản hồi xong!")
                return True

        # In progress
        mins = int(elapsed // 60)
        secs = int(elapsed % 60)
        print(f"   ... đang xử lý ({mins}m {secs}s)", end="\r")
        time.sleep(3)

    return True


def download_generated_image(page, image_name, output_folder):
    """Tìm và tải ảnh kết quả từ GPT."""
    import base64
    print(f"   🔍 Tìm ảnh kết quả...")
    time.sleep(8)  # Đợi ảnh render hoàn toàn

    # === DEBUG: Scan toàn bộ ảnh trong page bằng JavaScript ===
    try:
        all_image_info = page.evaluate("""
            () => {
                const results = [];
                // Tìm tất cả img elements trong page
                const allImgs = document.querySelectorAll('img');
                allImgs.forEach((img, idx) => {
                    const src = img.src || img.getAttribute('src') || '';
                    const alt = img.alt || '';
                    const width = img.naturalWidth || img.width || 0;
                    const height = img.naturalHeight || img.height || 0;
                    const parent = img.parentElement ? img.parentElement.tagName : '';
                    const grandparent = img.parentElement && img.parentElement.parentElement
                        ? img.parentElement.parentElement.className : '';
                    results.push({
                        index: idx,
                        src: src.substring(0, 200),
                        alt: alt.substring(0, 100),
                        width: width,
                        height: height,
                        parent: parent,
                        grandparentClass: grandparent.substring(0, 100),
                    });
                });
                return results;
            }
        """)
        print(f"   📊 Tổng số ảnh tìm thấy trên page: {len(all_image_info)}")
        for info in all_image_info:
            if info['width'] > 100 and info['height'] > 100:
                print(f"      [{info['index']}] {info['width']}x{info['height']} parent={info['parent']} src={info['src'][:80]}...")
    except Exception as e:
        print(f"   ⚠️ Debug scan lỗi: {e}")

    # === Cách 1: Dùng JavaScript tìm ảnh lớn trong response cuối cùng ===
    try:
        img_data = page.evaluate("""
            () => {
                // Tìm tất cả article hoặc div chứa response
                const articles = document.querySelectorAll('article, [data-message-author-role="assistant"], [data-testid*="conversation-turn"]');
                let lastArticle = null;
                // Lấy article cuối cùng (response mới nhất)
                for (const a of articles) {
                    lastArticle = a;
                }
                if (!lastArticle) {
                    // Fallback: tìm trong toàn page
                    lastArticle = document.body;
                }

                // Tìm tất cả ảnh lớn (generated image thường > 200px)
                const imgs = lastArticle.querySelectorAll('img');
                const candidates = [];
                for (const img of imgs) {
                    const w = img.naturalWidth || img.width || 0;
                    const h = img.naturalHeight || img.height || 0;
                    const src = img.src || '';
                    // Bỏ qua avatar, icon nhỏ
                    if (w > 200 && h > 200 && src) {
                        candidates.push({
                            src: src,
                            width: w,
                            height: h,
                        });
                    }
                }
                return candidates;
            }
        """)

        if img_data and len(img_data) > 0:
            # Lấy ảnh cuối cùng (ảnh mới nhất)
            target = img_data[-1]
            img_src = target['src']
            print(f"   🎯 Tìm thấy ảnh {target['width']}x{target['height']}: {img_src[:80]}...")

            # Xử lý theo loại URL
            if img_src.startswith('blob:'):
                # Blob URL: convert qua canvas -> base64
                print("   📦 Ảnh blob URL, đang convert...")
                b64_data = page.evaluate("""
                    (src) => {
                        return new Promise((resolve, reject) => {
                            const img = new Image();
                            img.crossOrigin = 'anonymous';
                            img.onload = () => {
                                const canvas = document.createElement('canvas');
                                canvas.width = img.naturalWidth;
                                canvas.height = img.naturalHeight;
                                const ctx = canvas.getContext('2d');
                                ctx.drawImage(img, 0, 0);
                                // Export as PNG
                                const dataUrl = canvas.toDataURL('image/png');
                                resolve(dataUrl);
                            };
                            img.onerror = () => reject('Failed to load blob image');
                            img.src = src;
                        });
                    }
                """, img_src)

                if b64_data and b64_data.startswith('data:'):
                    # Tách base64 data
                    header, data = b64_data.split(',', 1)
                    img_bytes = base64.b64decode(data)
                    # Lưu file (đổi extension thành .png nếu cần)
                    save_name = os.path.splitext(image_name)[0] + '.png'
                    save_path = os.path.join(output_folder, save_name)
                    with open(save_path, 'wb') as f:
                        f.write(img_bytes)
                    print(f"   💾 Đã tải (blob->png): {save_path}")
                    return True

            elif img_src.startswith('data:'):
                # Data URL: trực tiếp decode
                print("   📦 Ảnh data URL, đang decode...")
                header, data = img_src.split(',', 1)
                img_bytes = base64.b64decode(data)
                save_name = os.path.splitext(image_name)[0] + '.png'
                save_path = os.path.join(output_folder, save_name)
                with open(save_path, 'wb') as f:
                    f.write(img_bytes)
                print(f"   💾 Đã tải (data URL): {save_path}")
                return True

            elif img_src.startswith('http'):
                # HTTP URL: tải trực tiếp
                print("   📦 Ảnh HTTP URL, đang tải...")
                try:
                    response = page.request.get(img_src)
                    if response.ok and len(response.body()) > 5000:
                        save_path = os.path.join(output_folder, image_name)
                        with open(save_path, 'wb') as f:
                            f.write(response.body())
                        print(f"   💾 Đã tải (HTTP): {save_path}")
                        return True
                except Exception as e:
                    print(f"   ⚠️ HTTP download lỗi: {e}")

                # Fallback: dùng fetch trong browser context
                try:
                    b64_data = page.evaluate("""
                        async (url) => {
                            try {
                                const resp = await fetch(url);
                                const blob = await resp.blob();
                                return new Promise((resolve) => {
                                    const reader = new FileReader();
                                    reader.onloadend = () => resolve(reader.result);
                                    reader.readAsDataURL(blob);
                                });
                            } catch(e) {
                                return null;
                            }
                        }
                    """, img_src)

                    if b64_data and b64_data.startswith('data:'):
                        header, data = b64_data.split(',', 1)
                        img_bytes = base64.b64decode(data)
                        save_path = os.path.join(output_folder, image_name)
                        with open(save_path, 'wb') as f:
                            f.write(img_bytes)
                        print(f"   💾 Đã tải (fetch): {save_path}")
                        return True
                except Exception as e:
                    print(f"   ⚠️ Fetch download lỗi: {e}")

        else:
            print("   ⚠️ Không tìm thấy ảnh lớn trong response")

    except Exception as e:
        print(f"   ⚠️ Cách 1 (JS scan) lỗi: {e}")

    # === Cách 2: Click vào ảnh và tìm nút download trong modal ===
    try:
        # Tìm tất cả ảnh lớn trên page
        big_imgs = page.locator('img')
        count = big_imgs.count()
        print(f"   🔍 Cách 2: Thử click ảnh ({count} ảnh trên page)...")

        for idx in range(count - 1, max(count - 10, -1), -1):  # Duyệt ngược từ cuối
            try:
                img = big_imgs.nth(idx)
                box = img.bounding_box()
                if box and box['width'] > 200 and box['height'] > 200:
                    print(f"      Click ảnh [{idx}] ({int(box['width'])}x{int(box['height'])})")
                    img.click()
                    time.sleep(3)

                    # Tìm nút download
                    dl_selectors = [
                        'a[download]',
                        '[aria-label="Download"]',
                        '[aria-label="Tải xuống"]',
                        'button[aria-label="Download"]',
                    ]
                    for sel in dl_selectors:
                        dl_btn = page.locator(sel)
                        if dl_btn.count() > 0:
                            with page.expect_download(timeout=30000) as dl_info:
                                dl_btn.last.click()
                            download = dl_info.value
                            save_path = os.path.join(output_folder, image_name)
                            download.save_as(save_path)
                            print(f"   💾 Đã tải (click+download): {save_path}")
                            try:
                                page.keyboard.press("Escape")
                            except:
                                pass
                            return True

                    # Đóng modal
                    try:
                        page.keyboard.press("Escape")
                        time.sleep(1)
                    except:
                        pass
            except Exception:
                continue

    except Exception as e:
        print(f"   ⚠️ Cách 2 (click) lỗi: {e}")

    # === Cách 3: Scan toàn bộ ảnh bằng JS và lấy ảnh lớn nhất ===
    try:
        print("   🔍 Cách 3: Tìm ảnh lớn nhất trên page...")
        biggest = page.evaluate("""
            async () => {
                const imgs = document.querySelectorAll('img');
                let best = null;
                let bestArea = 0;
                for (const img of imgs) {
                    const w = img.naturalWidth || 0;
                    const h = img.naturalHeight || 0;
                    if (w * h > bestArea && w > 200 && h > 200) {
                        bestArea = w * h;
                        best = img;
                    }
                }
                if (!best) return null;

                // Convert to base64
                try {
                    const canvas = document.createElement('canvas');
                    canvas.width = best.naturalWidth;
                    canvas.height = best.naturalHeight;
                    const ctx = canvas.getContext('2d');
                    ctx.drawImage(best, 0, 0);
                    return canvas.toDataURL('image/png');
                } catch(e) {
                    // CORS issue, try fetch
                    if (best.src && best.src.startsWith('http')) {
                        try {
                            const resp = await fetch(best.src);
                            const blob = await resp.blob();
                            return new Promise((resolve) => {
                                const reader = new FileReader();
                                reader.onloadend = () => resolve(reader.result);
                                reader.readAsDataURL(blob);
                            });
                        } catch(e2) {
                            return best.src;
                        }
                    }
                    return best.src;
                }
            }
        """)

        if biggest:
            if biggest.startswith('data:'):
                header, data = biggest.split(',', 1)
                img_bytes = base64.b64decode(data)
                save_name = os.path.splitext(image_name)[0] + '.png'
                save_path = os.path.join(output_folder, save_name)
                with open(save_path, 'wb') as f:
                    f.write(img_bytes)
                print(f"   💾 Đã tải (canvas): {save_path}")
                return True
            elif biggest.startswith('http'):
                response = page.request.get(biggest)
                if response.ok and len(response.body()) > 5000:
                    save_path = os.path.join(output_folder, image_name)
                    with open(save_path, 'wb') as f:
                        f.write(response.body())
                    print(f"   💾 Đã tải (fallback HTTP): {save_path}")
                    return True

    except Exception as e:
        print(f"   ⚠️ Cách 3 lỗi: {e}")

    print(f"   ❌ Không tìm thấy ảnh kết quả cho {image_name}")
    return False


def start_new_chat(page):
    """Bắt đầu cuộc trò chuyện mới."""
    print("   🔄 Mở chat mới...")

    # Cách 1: Tìm nút New Chat
    try:
        new_chat_selectors = [
            '[data-testid="create-new-chat-button"]',
            'a[href="/"]',
            'nav a[href="/"]',
        ]
        for sel in new_chat_selectors:
            btn = page.locator(sel)
            if btn.count() > 0:
                btn.first.click()
                time.sleep(3)
                print("   ✅ Chat mới đã mở")
                return True
    except Exception as e:
        print(f"   ⚠️ Nút new chat: {e}")

    # Cách 2: Navigate trực tiếp
    try:
        page.goto(CHATGPT_URL, timeout=30000)
        time.sleep(5)
        print("   ✅ Chat mới đã mở (navigate)")
        return True
    except Exception as e:
        print(f"   ❌ Không thể mở chat mới: {e}")
        return False


def main():
    # Tạo thư mục output
    os.makedirs(OUTPUT_FOLDER, exist_ok=True)

    # Lấy danh sách ảnh
    images = get_image_files(IMAGE_FOLDER, START_FROM)
    if not images:
        print("❌ Không tìm thấy ảnh nào!")
        sys.exit(1)

    print(f"\n📁 Tìm thấy {len(images)} ảnh cần xử lý (từ {START_FROM:03d}.jpg):")
    for img in images:
        print(f"   - {os.path.basename(img)}")

    # Kiểm tra ảnh đã xử lý
    remaining = []
    for img in images:
        out_path = os.path.join(OUTPUT_FOLDER, os.path.basename(img))
        if os.path.exists(out_path):
            print(f"   ✅ Đã có: {os.path.basename(img)}")
        else:
            remaining.append(img)

    if not remaining:
        print("\n🎉 Tất cả ảnh đã được xử lý!")
        sys.exit(0)

    print(f"\n📋 Còn {len(remaining)} ảnh cần xử lý")

    # Bước 1: Mở Chrome thật với remote debugging
    chrome_process = launch_chrome_with_debug(DEBUG_PORT)

    # Bước 2: Kết nối Playwright vào Chrome
    with sync_playwright() as p:
        try:
            def connect_and_get_page():
                """Kết nối/reconnect vào Chrome và lấy page."""
                print(f"\n🔗 Đang kết nối Playwright vào Chrome (port {DEBUG_PORT})...")
                br = p.chromium.connect_over_cdp(f"http://localhost:{DEBUG_PORT}")
                print("   ✅ Kết nối thành công!")
                contexts = br.contexts
                if contexts:
                    pages = contexts[0].pages
                    pg = pages[0] if pages else contexts[0].new_page()
                else:
                    pg = br.new_context().new_page()
                return br, pg

            def get_active_page(br):
                """Lấy page đang hoạt động, xử lý khi page bị đóng."""
                try:
                    contexts = br.contexts
                    if contexts:
                        pages = contexts[0].pages
                        if pages:
                            # Kiểm tra page còn sống không
                            for pg in pages:
                                try:
                                    pg.title()  # Test nếu page còn hoạt động
                                    return pg
                                except:
                                    continue
                        # Không có page nào hoạt động, tạo mới
                        pg = contexts[0].new_page()
                        pg.goto(CHATGPT_URL, timeout=30000)
                        time.sleep(3)
                        return pg
                except:
                    pass
                return None

            browser, page = connect_and_get_page()

            # Đợi xác nhận
            wait_for_login(page)

            # Xử lý từng ảnh
            success_count = 0
            fail_count = 0

            for i, image_path in enumerate(remaining):
                img_name = os.path.basename(image_path)
                print(f"\n{'=' * 60}")
                print(f"📸 [{i + 1}/{len(remaining)}] Xử lý: {img_name}")
                print(f"{'=' * 60}")

                try:
                    # Kiểm tra page còn hoạt động không
                    try:
                        page.title()
                    except:
                        print("   ⚠️ Mất kết nối page, đang reconnect...")
                        # Thử lấy lại page từ browser hiện tại
                        page = get_active_page(browser)
                        if page is None:
                            # Reconnect hoàn toàn
                            try:
                                browser.close()
                            except:
                                pass
                            time.sleep(3)
                            browser, page = connect_and_get_page()
                            page.goto(CHATGPT_URL, timeout=30000)
                            time.sleep(5)
                        print("   ✅ Đã reconnect!")

                    # Upload ảnh + gửi prompt
                    if not upload_image_and_prompt(page, image_path, PROMPT_TEXT):
                        print(f"   ❌ Lỗi upload, bỏ qua...")
                        fail_count += 1
                        continue

                    # Đợi GPT xử lý xong
                    if not wait_for_response_complete(page, timeout_minutes=5):
                        print(f"   ❌ Timeout, bỏ qua...")
                        fail_count += 1
                        continue

                    # Tải ảnh kết quả
                    if not download_generated_image(page, img_name, OUTPUT_FOLDER):
                        print(f"   ❌ Không tải được ảnh, bỏ qua...")
                        fail_count += 1
                    else:
                        success_count += 1
                        print(f"   🎉 Thành công!")

                    # Đợi trước khi gửi ảnh tiếp
                    if i < len(remaining) - 1:
                        time.sleep(3)

                except Exception as e:
                    print(f"   ❌ Lỗi: {e}")
                    fail_count += 1

            # Tổng kết
            print(f"\n{'=' * 60}")
            print(f"🏁 HOÀN THÀNH!")
            print(f"   ✅ Thành công: {success_count}/{len(remaining)}")
            print(f"   ❌ Thất bại:   {fail_count}/{len(remaining)}")
            print(f"   📁 Output:     {OUTPUT_FOLDER}")
            print(f"{'=' * 60}")

        except Exception as e:
            print(f"❌ Lỗi kết nối: {e}")
            print("\nHãy thử:")
            print("1. Đóng tất cả Chrome")
            print("2. Chạy lại script")

        input("\n>>> Nhấn ENTER để kết thúc...")


if __name__ == "__main__":
    main()

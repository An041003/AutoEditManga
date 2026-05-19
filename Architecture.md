# Architecture

AutoEdit là pipeline bán tự động để đưa thoại tiếng Việt vào trang truyện đã clean chữ. Dự án ưu tiên chạy rời từng bước để dễ kiểm tra, sửa box thủ công, rồi mới render bằng ChatGPT qua Chrome. Không dùng luồng end-to-end một phát vì sai bbox hoặc lệch số thoại sẽ làm hỏng thứ tự cả trang.

## 1. Thành Phần Chính

```text
run_gui.py
gui/main.py
```

GUI PySide6 là control center của dự án. GUI đọc trạng thái từ `input/`, `debug/`, `output/`, gọi các script bằng `QProcess`, hiển thị dashboard, quản lý trang, sửa box, render GPT và xem log.

```text
resize_clean_pages.py
```

Resize ảnh clean trong `input/clean_pages/` về đúng kích thước ảnh gốc tương ứng trong `input/original_pages/`. Output mặc định nằm ở `output/resized_clean_pages/`.

```text
dialogue_pipeline.py
```

Pipeline deterministic trước khi render: đọc thoại, detect bubble bằng YOLO, sort theo thứ tự đọc manga, vẽ ảnh debug, kiểm tra số box với số dòng thoại, tạo `output/json/NNN.json` và `output/prompts/NNN_prompt.txt`.

```text
manual_box_editor.py
```

Công cụ sửa box thủ công. Manual box nằm ở `debug/manual_boxes/NNN.json`. Nếu file này tồn tại, `dialogue_pipeline.py` sẽ dùng manual box thay cho YOLO ở trang đó.

```text
render_with_gpt_browser.py
auto_edit_gpt.py
```

Tự động mở/kết nối Chrome qua remote debugging, upload ảnh và prompt/payload lên ChatGPT, chờ ảnh trả về rồi lưu output tương ứng. Workflow `type` dùng ảnh clean đã resize; `clean` và `replace` dùng ảnh gốc.

## 2. Cấu Trúc Thư Mục

```text
input/
  dialogues/
    1.md                         # thoại dịch, mỗi trang bắt đầu bằng dòng số trang
  original_pages/                # ảnh gốc còn chữ, dùng để detect box
  clean_pages/                   # ảnh đã clean chữ, nguồn để resize
  models/
    comic-speech-bubble-detector.pt

debug/
  boxes/                         # ảnh gốc có vẽ bbox + thứ tự đọc
  detect/                        # JSON debug khi count_mismatch hoặc cần soi detect
  manual_boxes/                  # box thủ công, override YOLO theo từng trang
  manual_preview/                # preview box thủ công
  logs/                          # jsonl log, run_summary, gui log
  browser_data/                  # profile Chrome cho render GPT
  chrome_debug_profile/          # profile Chrome/debug cũ hoặc phụ trợ

output/
  resized_clean_pages/           # clean pages đã resize đúng kích thước ảnh gốc
  json/                          # payload thoại + bbox, điều kiện để render
  prompts/                       # prompt text sinh từ payload
  rendered_pages/                # ảnh cuối sau khi GPT viết thoại
```

Quy ước tên trang ưu tiên dạng `001`, `002`, ... nhưng các hàm tìm file cũng hỗ trợ stem số như `1.jpg`.

## 3. Luồng Dữ Liệu Chuẩn

Luồng chuẩn hiện chia thành ba nhánh rõ ràng:

- `Clean`: tạo ảnh clean từ ảnh gốc. Detect bbox trước, gửi ảnh gốc + vị trí cần xóa lên GPT. Không trừ 10% bbox.
- `Type`: luồng cũ. Dùng ảnh clean đã có, resize về đúng size, detect/build payload thoại, rồi render chữ lên clean page qua GPT. Có trừ 10% bbox mặc định.
- `Replace`: gửi một lần ảnh gốc + bbox + thoại mới lên GPT để vừa xóa chữ cũ vừa viết thoại mới. Không trừ 10% bbox.

### Bước 1: Chuẩn bị input

Nguồn bắt buộc:

```text
input/dialogues/1.md
input/original_pages/NNN.jpg|png|webp
input/clean_pages/NNN.jpg|png|webp
input/models/comic-speech-bubble-detector.pt
```

File thoại được parse theo rule đơn giản: dòng chỉ chứa số là mốc trang; các dòng không rỗng sau đó là từng thoại độc lập của trang. Không tự gộp, không tự tách, không tự sửa nội dung thoại.

### Bước 2A: Clean - detect rồi gửi vùng cần xóa

Prepare payload:

```powershell
.\venv\Scripts\python.exe dialogue_pipeline.py --workflow clean
```

Input:

```text
input/original_pages/
input/models/comic-speech-bubble-detector.pt
debug/manual_boxes/ nếu có
```

Output:

```text
debug/clean_boxes/NNN_clean_debug.ext
output/clean_json/NNN.json
output/clean_prompts/NNN_clean_prompt.txt
debug/logs/clean_processed_pages.jsonl
debug/logs/clean_skipped_pages.jsonl
```

Render GPT:

```powershell
.\venv\Scripts\python.exe render_with_gpt_browser.py --workflow clean
```

Render input/output:

```text
output/clean_json/NNN.json
input/original_pages/NNN.ext
-> input/clean_pages/NNN.ext
-> debug/logs/gpt_clean_pages.jsonl
```

Luồng clean dùng bbox đầy đủ từ YOLO/manual box, `bbox_inset_ratio = 0.0`. Mục tiêu là chỉ xóa chữ trong bbox, giữ nguyên bubble, panel, nhân vật và nền.

### Bước 2: Resize clean pages

```powershell
.\venv\Scripts\python.exe resize_clean_pages.py
```

Input:

```text
input/clean_pages/
input/original_pages/
```

Output:

```text
output/resized_clean_pages/
debug/logs/resized_clean_pages.jsonl
```

Nếu ảnh clean đã cùng size ảnh gốc, script copy sang output theo mặc định. Script không ghi đè `input/clean_pages/` trừ khi chạy với `--in-place`.

### Bước 3: Detect box và tạo payload

```powershell
.\venv\Scripts\python.exe dialogue_pipeline.py
```

Input mặc định:

```text
input/dialogues/1.md
input/original_pages/
output/resized_clean_pages/
input/models/comic-speech-bubble-detector.pt
debug/manual_boxes/ nếu có
```

Output:

```text
debug/boxes/NNN_debug.ext
debug/detect/NNN_detect_debug.json nếu count_mismatch
debug/logs/processed_pages.jsonl
debug/logs/skipped_pages.jsonl
debug/logs/run_summary.json
output/json/NNN.json
output/prompts/NNN_prompt.txt
```

YOLO detect trên ảnh gốc còn chữ. Bbox sau detect được sort theo manga order: từ phải qua trái trong cùng hàng, từ trên xuống dưới giữa các hàng. Bbox detect mặc định bị inset mỗi cạnh `10%` để chữ không tràn sát viền bubble:

```powershell
.\venv\Scripts\python.exe dialogue_pipeline.py --bbox-inset-ratio 0.1
```

Chỉ khi số box bằng số dòng thoại, pipeline mới tạo JSON render. Nếu lệch, trang bị skip và có debug để sửa thủ công.

### Bước 4: Sửa box thủ công

Tạo manual JSON từ payload/debug sẵn có:

```powershell
.\venv\Scripts\python.exe manual_box_editor.py init --page 18
```

Vẽ preview:

```powershell
.\venv\Scripts\python.exe manual_box_editor.py preview --page 18
```

Mở editor OpenCV để vẽ/xóa box:

```powershell
.\venv\Scripts\python.exe manual_box_editor.py draw --page 18
```

Sau khi sửa, build lại payload trang đó:

```powershell
.\venv\Scripts\python.exe dialogue_pipeline.py --start-page 18 --end-page 18 --append-logs
```

Trong GUI, màn `Sửa Box` có thể kéo để thêm box, kéo thân/cạnh/góc để sửa vị trí/kích thước, sửa từng dòng thoại, tách dòng bằng Enter, nhập `STT` để sắp xếp lại thoại và lưu về `input/dialogues/1.md`.

### Bước 5: Render GPT

```powershell
.\venv\Scripts\python.exe render_with_gpt_browser.py
```

Input:

```text
output/json/NNN.json
output/resized_clean_pages/NNN.ext
```

Output:

```text
output/rendered_pages/NNN.png
debug/logs/gpt_render_pages.jsonl
```

Script mở/kết nối Chrome với remote debugging, dùng ngay chat hiện tại, upload ảnh clean đã resize và prompt tạo từ JSON. Nếu muốn cố ý mở chat mới cho từng trang thì dùng `--new-chat-each-page`. Nếu output đã tồn tại, script bỏ qua trừ khi có `--force` hoặc payload mới hơn output.

### Bước 6: Replace - clean và type trong một lần

Prepare payload:

```powershell
.\venv\Scripts\python.exe dialogue_pipeline.py --workflow replace
```

Input:

```text
input/dialogues/1.md
input/original_pages/
input/models/comic-speech-bubble-detector.pt
debug/manual_boxes/ nếu có
```

Output:

```text
debug/replace_boxes/NNN_replace_debug.ext
debug/replace_detect/NNN_replace_detect_debug.json nếu count_mismatch
output/replace_json/NNN.json
output/replace_prompts/NNN_replace_prompt.txt
debug/logs/replace_processed_pages.jsonl
debug/logs/replace_skipped_pages.jsonl
```

Render GPT:

```powershell
.\venv\Scripts\python.exe render_with_gpt_browser.py --workflow replace
```

Render input/output:

```text
output/replace_json/NNN.json
input/original_pages/NNN.ext
-> output/replaced_pages/NNN.png
-> debug/logs/gpt_replace_pages.jsonl
```

Luồng replace dùng bbox đầy đủ, `bbox_inset_ratio = 0.0`, vì GPT phải xóa chữ cũ trước khi viết thoại mới. Giống luồng type, replace vẫn chặn cứng khi số bbox khác số dòng thoại.

## 4. Lệnh Thường Dùng

Chạy GUI:

```powershell
.\venv\Scripts\python.exe run_gui.py
```

Cài dependency:

```powershell
.\venv\Scripts\python.exe -m pip install -r requirements.txt
```

Chạy một khoảng trang:

```powershell
.\venv\Scripts\python.exe resize_clean_pages.py --start-page 18 --end-page 20
.\venv\Scripts\python.exe dialogue_pipeline.py --start-page 18 --end-page 20
.\venv\Scripts\python.exe render_with_gpt_browser.py --start-page 18 --end-page 20
```

Render lại dù đã có output:

```powershell
.\venv\Scripts\python.exe render_with_gpt_browser.py --start-page 18 --end-page 18 --force
```

## 5. Trạng Thái Trang

Một trang được xem là sẵn sàng render khi có:

```text
output/json/NNN.json
output/resized_clean_pages/NNN.ext
```

Một trang cần kiểm tra/sửa khi có:

```text
debug/boxes/NNN_debug.ext
debug/detect/NNN_detect_debug.json
debug/logs/skipped_pages.jsonl ghi reason=count_mismatch
```

Một trang đã dùng override thủ công khi có:

```text
debug/manual_boxes/NNN.json
```

## 6. Nguyên Tắc Thiết Kế

- `input/` là nguồn dữ liệu, không ghi đè trong các bước xử lý bình thường.
- `debug/` là nơi soi lỗi, log, manual override và dữ liệu Chrome tạm.
- `output/` là dữ liệu sinh ra cho bước kế tiếp và kết quả cuối.
- Không render trang chưa có `output/json/NNN.json`.
- Không cố ghép thoại khi số box và số dòng thoại lệch.
- Luôn kiểm tra `debug/boxes/` trước khi render hàng loạt.
- Manual box là source of truth cho trang đó nếu tồn tại.

## 7. Workflow Clean Và Replace

GUI và CLI hiện có ba workflow GPT:

- `type`: luồng cũ. Detect trên ảnh gốc, tạo `output/json/`, rồi render thoại lên `output/resized_clean_pages/` qua GPT. Bbox detect vẫn inset mặc định `0.1`.
- `clean`: detect trước rồi gửi ảnh gốc kèm bbox cần xóa lên GPT. Payload ở `output/clean_json/`, prompt ở `output/clean_prompts/`, debug ở `debug/clean_boxes/`, ảnh clean trả về `input/clean_pages/`. Bbox không inset, `bbox_inset_ratio = 0.0`.
- `replace`: detect trước rồi gửi một lần ảnh gốc kèm bbox và thoại mới để GPT vừa xóa chữ cũ vừa type thoại mới. Payload ở `output/replace_json/`, prompt ở `output/replace_prompts/`, debug ở `debug/replace_boxes/`, ảnh cuối ở `output/replaced_pages/`. Bbox không inset, `bbox_inset_ratio = 0.0`.

Lệnh chuẩn:

```powershell
.\venv\Scripts\python.exe dialogue_pipeline.py --workflow clean
.\venv\Scripts\python.exe render_with_gpt_browser.py --workflow clean
.\venv\Scripts\python.exe dialogue_pipeline.py --workflow replace
.\venv\Scripts\python.exe render_with_gpt_browser.py --workflow replace
```

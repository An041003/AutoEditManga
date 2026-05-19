# AutoEditManga

AutoEditManga là bộ công cụ bán tự động để xử lý trang truyện manga: resize ảnh clean, detect speech bubble, ghép bbox với thoại tiếng Việt, sửa box thủ công khi cần, rồi render ảnh qua ChatGPT bằng Chrome.

## Tính năng chính

- GUI PySide6 để theo dõi trạng thái trang, chạy pipeline, sửa box và render.
- Resize ảnh clean theo đúng kích thước ảnh gốc.
- Detect speech bubble bằng YOLO và sort theo thứ tự đọc manga: phải sang trái, trên xuống dưới.
- Chặn render khi số box và số dòng thoại không khớp.
- Hỗ trợ manual box override trong `debug/manual_boxes/`.
- Có 3 workflow: `type`, `clean`, `replace`.

## Cài đặt

Yêu cầu:

- Windows
- Python 3.11 trở lên
- Google Chrome, dùng cho bước render qua ChatGPT

Tạo môi trường ảo và cài dependency:

```powershell
python -m venv venv
.\venv\Scripts\python.exe -m pip install --upgrade pip
.\venv\Scripts\python.exe -m pip install -r requirements.txt
```

Tải YOLO model và đặt tại:

```text
input/models/comic-speech-bubble-detector.pt
```

Nguồn model:

```text
https://huggingface.co/ogkalu/comic-speech-bubble-detector-yolov8m/resolve/main/comic-speech-bubble-detector.pt
```

## Chuẩn bị dữ liệu

Đặt file theo cấu trúc sau:

```text
input/
  dialogues/
    1.md
  original_pages/
    001.jpg
    002.jpg
  clean_pages/
    001.jpg
    002.jpg
  models/
    comic-speech-bubble-detector.pt
```

Quy tắc file thoại `input/dialogues/1.md`:

```text
1
Thoại thứ nhất của trang 1
Thoại thứ hai của trang 1

2
Thoại thứ nhất của trang 2
```

Dòng chỉ có số là số trang. Mỗi dòng không rỗng sau đó là một dòng thoại riêng.

## Chạy bằng GUI

```powershell
.\venv\Scripts\python.exe run_gui.py
```

GUI là cách dùng chính: xem trạng thái từng trang, chạy resize/build/render, sửa box thủ công và xem log.

## Chạy bằng CLI

Resize ảnh clean:

```powershell
.\venv\Scripts\python.exe resize_clean_pages.py
```

Build bbox, JSON và prompt cho workflow `type`:

```powershell
.\venv\Scripts\python.exe dialogue_pipeline.py
```

Render qua ChatGPT:

```powershell
.\venv\Scripts\python.exe render_with_gpt_browser.py
```

Chạy một khoảng trang:

```powershell
.\venv\Scripts\python.exe resize_clean_pages.py --start-page 18 --end-page 20
.\venv\Scripts\python.exe dialogue_pipeline.py --start-page 18 --end-page 20
.\venv\Scripts\python.exe render_with_gpt_browser.py --start-page 18 --end-page 20
```

Render lại dù output đã tồn tại:

```powershell
.\venv\Scripts\python.exe render_with_gpt_browser.py --start-page 18 --end-page 18 --force
```

## Workflow

### Type

Dùng khi bạn đã có ảnh clean trong `input/clean_pages/`.

```powershell
.\venv\Scripts\python.exe resize_clean_pages.py
.\venv\Scripts\python.exe dialogue_pipeline.py --workflow type
.\venv\Scripts\python.exe render_with_gpt_browser.py --workflow type
```

Output chính:

```text
output/resized_clean_pages/
output/json/
output/prompts/
output/rendered_pages/
```

### Clean

Dùng ChatGPT để xóa chữ cũ từ ảnh gốc, lưu ảnh clean vào `input/clean_pages/`.

```powershell
.\venv\Scripts\python.exe dialogue_pipeline.py --workflow clean
.\venv\Scripts\python.exe render_with_gpt_browser.py --workflow clean --force
```

### Replace

Gửi ảnh gốc, bbox và thoại mới để ChatGPT vừa xóa chữ cũ vừa viết thoại mới.

```powershell
.\venv\Scripts\python.exe dialogue_pipeline.py --workflow replace
.\venv\Scripts\python.exe render_with_gpt_browser.py --workflow replace
```

## Sửa box thủ công

Tạo manual box từ dữ liệu detect/payload hiện có:

```powershell
.\venv\Scripts\python.exe manual_box_editor.py init --page 18
```

Vẽ preview:

```powershell
.\venv\Scripts\python.exe manual_box_editor.py preview --page 18
```

Mở editor OpenCV để vẽ/sửa box:

```powershell
.\venv\Scripts\python.exe manual_box_editor.py draw --page 18
```

Sau khi sửa box, build lại trang đó:

```powershell
.\venv\Scripts\python.exe dialogue_pipeline.py --start-page 18 --end-page 18 --append-logs
```

## Lưu ý khi render ChatGPT

- Chrome sẽ được mở bằng remote debugging.
- Cần đăng nhập ChatGPT trong Chrome trước khi render.
- Không render trang chưa có `output/json/NNN.json`.
- Nếu số bbox khác số dòng thoại, trang sẽ bị skip và cần kiểm tra trong `debug/boxes/` hoặc `debug/detect/`.

## Tài liệu

Xem thêm [Architecture.md](Architecture.md) để hiểu chi tiết cấu trúc và luồng dữ liệu của dự án.

from __future__ import annotations

import sys


def main() -> int:
    try:
        from gui.main import main as gui_main
    except ImportError as exc:
        if "PySide6" in str(exc):
            print("Missing PySide6. Install it with:")
            print(r".\venv\Scripts\python.exe -m pip install -r requirements.txt")
            return 2
        raise

    return gui_main()


if __name__ == "__main__":
    raise SystemExit(main())

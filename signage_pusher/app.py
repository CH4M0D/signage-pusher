"""Entry point: python -m signage_pusher.app  (or the built SignagePusher.exe)."""

from __future__ import annotations

import sys


def main() -> int:
    from PySide6.QtWidgets import QApplication

    from signage_pusher.models import Store
    from signage_pusher.ui import icons, theme
    from signage_pusher.ui.main_window import MainWindow

    if sys.platform == "win32":   # own taskbar icon instead of Python's
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("SignagePusher.App")
        except Exception:
            pass
    app = QApplication(sys.argv)
    app.setApplicationName("Signage Pusher")
    theme.apply(app)
    app.setWindowIcon(icons.app_icon())
    store = Store()
    win = MainWindow(store)
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())

"""Entry point: python -m signage_pusher.app  (or the built SignagePusher.exe)."""

from __future__ import annotations

import sys


def main() -> int:
    from PySide6.QtWidgets import QApplication

    from signage_pusher.models import Store
    from signage_pusher.ui.main_window import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName("Signage Pusher")
    app.setStyle("Fusion")
    store = Store()
    win = MainWindow(store)
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())

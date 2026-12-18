"""Line icons drawn as small SVGs (24×24, 2 px stroke), coloured on demand. No icon files needed."""

from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QIcon, QImage, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

INK = "#334155"       # default icon colour (slate)
ACCENT = "#2563eb"    # blue
WHITE = "#ffffff"
DANGER = "#dc2626"
SUCCESS = "#16a34a"

_PATHS = {
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "edit": '<path d="M4 20h4L19 9l-4-4L4 16v4z"/><path d="M13.5 6.5l4 4"/>',
    "trash": '<path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13"/><path d="M10 11v6M14 11v6"/>',
    "refresh": '<path d="M20 11a8 8 0 0 0-14.3-4.9L4 8"/><path d="M4 4v4h4"/>'
               '<path d="M4 13a8 8 0 0 0 14.3 4.9L20 16"/><path d="M20 20v-4h-4"/>',
    "radar": '<circle cx="12" cy="12" r="2"/><path d="M8.5 15.5a5 5 0 0 1 0-7M15.5 8.5a5 5 0 0 1 0 7"/>'
             '<path d="M5.6 18.4a9 9 0 0 1 0-12.8M18.4 5.6a9 9 0 0 1 0 12.8"/>',
    "check-all": '<rect x="3.5" y="3.5" width="17" height="17" rx="3"/><path d="M8 12l3 3 5-6"/>',
    "check-none": '<rect x="3.5" y="3.5" width="17" height="17" rx="3"/>',
    "send": '<path d="M21 3L10 14"/><path d="M21 3l-7 18-4-7-7-4 18-7z"/>',
    "upload": '<path d="M12 15V4M7 9l5-5 5 5"/><path d="M4 15v4a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-4"/>',
    "settings": '<path d="M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12M20 18h0"/>'
                '<circle cx="16" cy="6" r="2"/><circle cx="10" cy="12" r="2"/><circle cx="18" cy="18" r="2"/>',
    "x": '<path d="M6 6l12 12M18 6L6 18"/>',
    "up": '<path d="M12 19V5M6 11l6-6 6 6"/>',
    "down": '<path d="M12 5v14M6 13l6 6 6-6"/>',
    "camera": '<path d="M4 8h3l2-3h6l2 3h3v11H4z"/><circle cx="12" cy="13" r="3.5"/>',
    "monitor": '<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 16v4"/>',
    "wrench": '<path d="M14.5 6.5a4 4 0 0 0 5 5L12 19a2.1 2.1 0 0 1-3-3l7.5-7.5a4 4 0 0 0-5-5l2.5 2.5-1 2-2 1z"/>',
    "undo": '<path d="M9 14L4 9l5-5"/><path d="M4 9h10a6 6 0 0 1 0 12h-3"/>',
    "file-plus": '<path d="M14 3H6v18h12V7z"/><path d="M14 3v4h4M12 11v6M9 14h6"/>',
    "video": '<rect x="3" y="6" width="13" height="12" rx="2"/><path d="M16 10l5-3v10l-5-3z"/>',
    "image": '<rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="9" cy="10" r="2"/>'
             '<path d="M21 16l-5-5-9 9"/>',
    "screen-add": '<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 7v6M9 10h6"/>',
}


def _svg(name: str, color: str) -> bytes:
    body = _PATHS[name]
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" '
            f'stroke-width="2" stroke-linecap="round" stroke-linejoin="round">{body}</svg>').encode()


def _render(svg: bytes, size: int) -> QPixmap:
    img = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    QSvgRenderer(QByteArray(svg)).render(p, QRectF(0, 0, size, size))
    p.end()
    return QPixmap.fromImage(img)


@lru_cache(maxsize=None)
def icon(name: str, color: str = INK, disabled: str = "#a3acb9") -> QIcon:
    ic = QIcon()
    for size in (16, 20, 24, 32, 48):
        ic.addPixmap(_render(_svg(name, color), size), QIcon.Normal)
        ic.addPixmap(_render(_svg(name, disabled), size), QIcon.Disabled)
    return ic


APP_SVG = b"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
  <defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">
    <stop offset="0" stop-color="#3b82f6"/><stop offset="1" stop-color="#1d4ed8"/></linearGradient></defs>
  <rect x="2" y="2" width="60" height="60" rx="14" fill="url(#g)"/>
  <rect x="12" y="16" width="40" height="26" rx="3" fill="none" stroke="#fff" stroke-width="4"/>
  <path d="M27 23v12l10-6z" fill="#fff"/>
  <path d="M24 50h16" stroke="#fff" stroke-width="4" stroke-linecap="round"/>
</svg>"""


@lru_cache(maxsize=None)
def app_icon() -> QIcon:
    ic = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        ic.addPixmap(_render(APP_SVG, size))
    return ic


def save_app_ico(path: str) -> bool:
    """Write the app icon as a Windows .ico (used by the build for the .exe)."""
    return _render(APP_SVG, 256).save(path, "ICO")


def save_wizard_images(small_path: str, large_path: str) -> bool:
    """Installer artwork: a small logo (top right) and a tall side panel, as BMP."""
    from PySide6.QtGui import QColor, QFont, QLinearGradient

    small = QImage(58, 58, QImage.Format_RGB32)
    small.fill(QColor("#ffffff"))
    p = QPainter(small)
    p.setRenderHint(QPainter.Antialiasing)
    QSvgRenderer(QByteArray(APP_SVG)).render(p, QRectF(5, 5, 48, 48))
    p.end()

    large = QImage(164, 314, QImage.Format_RGB32)
    p = QPainter(large)
    p.setRenderHint(QPainter.Antialiasing)
    g = QLinearGradient(0, 0, 164, 314)
    g.setColorAt(0, QColor("#0f172a"))
    g.setColorAt(1, QColor("#1e3a5f"))
    p.fillRect(large.rect(), g)
    QSvgRenderer(QByteArray(APP_SVG)).render(p, QRectF(42, 70, 80, 80))
    p.setPen(QColor("#ffffff"))
    f = QFont("Segoe UI", 13)
    f.setBold(True)
    p.setFont(f)
    p.drawText(QRectF(0, 168, 164, 30), Qt.AlignCenter, "Signage Pusher")
    p.setPen(QColor("#94a3b8"))
    p.setFont(QFont("Segoe UI", 8))
    p.drawText(QRectF(10, 198, 144, 40), Qt.AlignCenter | Qt.TextWordWrap, "Content for your signage screens")
    p.end()
    return small.save(small_path, "BMP") and large.save(large_path, "BMP")

"""Regenerates aeroclick.ico and splash.png from the painting code in aero_clicker.py.

    python tools/make_assets.py
"""
import math
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QColor, QFont, QImage, QLinearGradient, QPainter,
                           QPainterPath, QPen, QRadialGradient)
from PySide6.QtWidgets import QApplication

app = QApplication.instance() or QApplication(sys.argv)
import aero_clicker as ac  # noqa: E402

W, H, R = 480, 300, 22
MAGENTA = QColor(255, 0, 255)  # PyInstaller's splash treats pure magenta as see-through


def splash() -> QImage:
    img = QImage(W, H, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    body = QRectF(0, 0, W, H)
    clip = QPainterPath()
    clip.addRoundedRect(body, R, R)
    p.setClipPath(clip)

    sky = QLinearGradient(0, 0, 0, H)
    sky.setColorAt(0.0, QColor("#1a8fd6"))
    sky.setColorAt(0.45, QColor("#6ccaf5"))
    sky.setColorAt(1.0, QColor("#d9f5ff"))
    p.fillRect(body, sky)
    sun = QRadialGradient(QPointF(W * 0.85, 20), W * 0.5)
    sun.setColorAt(0, QColor(255, 255, 255, 210))
    sun.setColorAt(0.3, QColor(255, 255, 240, 70))
    sun.setColorAt(1, QColor(255, 255, 255, 0))
    p.fillRect(body, sun)

    for yy, amp, alpha, thick in ((0.38, 50, 80, 40), (0.5, -35, 55, 26)):
        path = QPainterPath()
        path.moveTo(-20, H * yy)
        path.cubicTo(W * 0.3, H * yy - amp, W * 0.6, H * yy + amp, W + 20, H * yy - amp * 0.4)
        g = QLinearGradient(0, 0, W, 0)
        g.setColorAt(0, QColor(255, 255, 255, 0))
        g.setColorAt(0.5, QColor(255, 255, 255, alpha))
        g.setColorAt(1, QColor(255, 255, 255, 0))
        p.setPen(QPen(g, thick, Qt.SolidLine, Qt.RoundCap))
        p.drawPath(path)

    p.setPen(Qt.NoPen)
    for base, amp, c1, c2 in ((0.78, 22, "#a6ec6c", "#4fb52d"), (0.86, 16, "#7fdc48", "#2f9a1e")):
        hill = QPainterPath()
        hill.moveTo(0, H)
        hill.lineTo(0, H * base)
        hill.cubicTo(W * 0.35, H * base - amp, W * 0.6, H * base + amp, W, H * base - amp * 0.6)
        hill.lineTo(W, H)
        hill.closeSubpath()
        hg = QLinearGradient(0, H * base - amp, 0, H)
        hg.setColorAt(0, QColor(c1))
        hg.setColorAt(1, QColor(c2))
        p.setBrush(hg)
        p.drawPath(hill)

    rnd = random.Random(7)
    for _ in range(14):
        r = rnd.uniform(5, 20)
        c = QPointF(rnd.uniform(0, W), rnd.uniform(0, H * 0.8))
        g = QRadialGradient(c, r)
        g.setColorAt(0.0, QColor(255, 255, 255, 10))
        g.setColorAt(0.72, QColor(255, 255, 255, 35))
        g.setColorAt(0.93, QColor(255, 255, 255, 150))
        g.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.setBrush(g)
        p.drawEllipse(c, r, r)
        hl = QPointF(c.x() - r * 0.38, c.y() - r * 0.42)
        g2 = QRadialGradient(hl, r * 0.35)
        g2.setColorAt(0, QColor(255, 255, 255, 220))
        g2.setColorAt(1, QColor(255, 255, 255, 0))
        p.setBrush(g2)
        p.drawEllipse(hl, r * 0.35, r * 0.35)

    logo = ac.make_logo(112)
    p.drawPixmap(int(W / 2 - 56), 34, logo)

    f = QFont()
    f.setFamilies(["Segoe UI", "DejaVu Sans"])
    f.setPixelSize(34)
    f.setBold(True)
    p.setFont(f)
    title = QRectF(0, 152, W, 46)
    p.setPen(QColor(0, 60, 110, 120))
    p.drawText(title.translated(0, 2), Qt.AlignCenter, ac.APP_NAME)
    p.setPen(QColor("white"))
    p.drawText(title, Qt.AlignCenter, ac.APP_NAME)
    f.setPixelSize(13)
    f.setBold(False)
    p.setFont(f)
    p.setPen(QColor(255, 255, 255, 230))
    p.drawText(QRectF(0, 196, W, 20), Qt.AlignCenter, f"v{ac.APP_VERSION}")

    p.setClipping(False)
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor(255, 255, 255, 220), 2))
    p.drawRoundedRect(body.adjusted(1, 1, -1, -1), R - 1, R - 1)
    p.end()

    # flatten: no soft alpha allowed, so mostly-clear pixels become magenta
    out = QImage(W, H, QImage.Format_RGB32)
    rim = QColor("#bfe6fa")
    for y in range(H):
        for x in range(W):
            c = img.pixelColor(x, y)
            a = c.alpha()
            if a < 140:
                out.setPixelColor(x, y, MAGENTA)
            elif a < 255:
                t = a / 255
                out.setPixelColor(x, y, QColor(int(c.red() * t + rim.red() * (1 - t)),
                                               int(c.green() * t + rim.green() * (1 - t)),
                                               int(c.blue() * t + rim.blue() * (1 - t))))
            else:
                out.setPixelColor(x, y, c)
    return out


if __name__ == "__main__":
    print("splash.png", splash().save(str(ROOT / "splash.png")))
    print("aeroclick.ico", ac.make_logo(256).save(str(ROOT / "aeroclick.ico"), "ICO"))

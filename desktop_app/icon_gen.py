# -*- coding: utf-8 -*-
"""Generate a crisp Geta AI multi-size .ico file with Gemini-gradient sparkle emblem."""

import os
import struct

from PyQt6.QtCore import QBuffer, QIODevice, QPointF, Qt
from PyQt6.QtGui import QBrush, QColor, QImage, QLinearGradient, QPainter, QPainterPath, QPen


def render_geta_image(size: int = 256) -> QImage:
    img = QImage(size, size, QImage.Format.Format_RGBA8888)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    margin = size * 0.06
    rect_f = img.rect().adjusted(int(margin), int(margin), -int(margin), -int(margin))
    path = QPainterPath()
    path.addRoundedRect(float(rect_f.x()), float(rect_f.y()), float(rect_f.width()), float(rect_f.height()), size * 0.24, size * 0.24)

    bg = QLinearGradient(0, 0, size, size)
    bg.setColorAt(0.0, QColor(12, 16, 28))
    bg.setColorAt(1.0, QColor(5, 7, 13))
    p.fillPath(path, QBrush(bg))

    border_grad = QLinearGradient(0, 0, size, size)
    border_grad.setColorAt(0.0, QColor(76, 141, 246, 220))
    border_grad.setColorAt(0.5, QColor(155, 114, 203, 220))
    border_grad.setColorAt(1.0, QColor(217, 101, 112, 220))
    p.setPen(QPen(QBrush(border_grad), max(2.0, size * 0.035)))
    p.drawPath(path)

    # 4-point Gemini-style star in center
    cx, cy = size * 0.5, size * 0.5
    r_out = size * 0.30
    r_in = size * 0.085
    star = QPainterPath()
    pts = [
        QPointF(cx, cy - r_out),
        QPointF(cx + r_in, cy - r_in),
        QPointF(cx + r_out, cy),
        QPointF(cx + r_in, cy + r_in),
        QPointF(cx, cy + r_out),
        QPointF(cx - r_in, cy + r_in),
        QPointF(cx - r_out, cy),
        QPointF(cx - r_in, cy - r_in),
    ]
    star.moveTo(pts[0])
    for pt in pts[1:]:
        star.lineTo(pt)
    star.closeSubpath()

    star_grad = QLinearGradient(cx - r_out, cy - r_out, cx + r_out, cy + r_out)
    star_grad.setColorAt(0.0, QColor(76, 141, 246))
    star_grad.setColorAt(0.5, QColor(155, 114, 203))
    star_grad.setColorAt(1.0, QColor(217, 101, 112))
    p.fillPath(star, QBrush(star_grad))
    p.end()
    return img


def generate_ico(out_path: str) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    sizes = [256, 128, 64, 48, 32, 16]
    png_blobs = []
    for sz in sizes:
        img = render_geta_image(sz)
        buf = QBuffer()
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        img.save(buf, "PNG")
        png_blobs.append((sz, bytes(buf.data())))

    header = struct.pack("<HHH", 0, 1, len(png_blobs))
    entries = []
    offset = 6 + 16 * len(png_blobs)
    for sz, blob in png_blobs:
        w = 0 if sz >= 256 else sz
        h = 0 if sz >= 256 else sz
        entries.append(struct.pack("<BBBBHHII", w, h, 0, 0, 1, 32, len(blob), offset))
        offset += len(blob)

    with open(out_path, "wb") as f:
        f.write(header)
        for e in entries:
            f.write(e)
        for _, blob in png_blobs:
            f.write(blob)
    return out_path


if __name__ == "__main__":
    from PyQt6.QtWidgets import QApplication
    import sys

    app = QApplication(sys.argv)
    target = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "geta.ico")
    print(generate_ico(target))

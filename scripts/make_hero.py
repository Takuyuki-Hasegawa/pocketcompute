"""Build docs/hero.png: AI photo (docs/hero_photo_src.jpg, FLUX.1 schnell) on the right, words on the left."""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QLinearGradient, QPainter, QPen

app = QGuiApplication([])
SC = 2
W, H = 1280 * SC, 640 * SC
photo = QImage("docs/hero_photo_src.jpg").scaled(H, H, Qt.KeepAspectRatio, Qt.SmoothTransformation)
img = QImage(W, H, QImage.Format_RGB32)
img.fill(QColor("#03050b"))
p = QPainter(img)
p.setRenderHint(QPainter.Antialiasing)
p.setRenderHint(QPainter.TextAntialiasing)
p.drawImage(W - photo.width(), 0, photo)
g = QLinearGradient(0, 0, W, 0)  # fade the photo into the dark left side
g.setColorAt(0.0, QColor(3, 5, 11, 255))
g.setColorAt(0.50, QColor(3, 5, 11, 255))
g.setColorAt(0.60, QColor(3, 5, 11, 90))
g.setColorAt(0.68, QColor(3, 5, 11, 0))
p.fillRect(0, 0, W, H, g)


def font(px, bold=False, spacing=0.0):
    f = QFont("Segoe UI")
    f.setPixelSize(px * SC)
    f.setBold(bold)
    f.setLetterSpacing(QFont.AbsoluteSpacing, spacing * SC)
    return f


def text(x, y, s, px, color, bold=False, spacing=0.0):
    p.setFont(font(px, bold, spacing))
    p.setPen(QColor(color))
    p.drawText(QPointF(x * SC, y * SC), s)


p.setPen(Qt.NoPen)
p.setBrush(QColor("#ff7d46"))
p.drawRoundedRect(QRectF(80 * SC, 104 * SC, 22 * SC, 36 * SC), 5 * SC, 5 * SC)
p.setBrush(QColor(255, 255, 255, 235))
p.drawRoundedRect(QRectF(84 * SC, 109 * SC, 14 * SC, 22 * SC), 2.5 * SC, 2.5 * SC)
p.drawEllipse(QPointF(91 * SC, 135.5 * SC), 1.8 * SC, 1.8 * SC)
text(114, 134, "PocketCompute", 30, "#eceff5", True, 0.5)
text(80, 218, "Use your phone's CPU", 44, "#ffffff", True)
text(80, 272, "from your PC —", 44, "#ffffff", True)
text(80, 326, "and get work done faster.", 44, "#ff8a57", True)
text(82, 384, "Plug an old Android phone into USB. Your PC hands it", 21, "#a3abbd")
text(82, 412, "part of the work. No app to install. Works from Python.", 21, "#a3abbd")
p.setPen(QPen(QColor(255, 255, 255, 36), 1 * SC))
p.setBrush(QColor(255, 255, 255, 18))
p.drawRoundedRect(QRectF(80 * SC, 446 * SC, 452 * SC, 46 * SC), 23 * SC, 23 * SC)
p.setPen(Qt.NoPen)
p.setBrush(QColor("#40d6b2"))
p.drawEllipse(QPointF(106 * SC, 469 * SC), 6 * SC, 6 * SC)
x = 122 * SC
for part, bold in (("Measured: ", False), ("22–54% less time ", True), ("with one phone", False)):
    p.setFont(font(19, bold))
    p.setPen(QColor("#eceff5"))
    p.drawText(QPointF(x, 476 * SC), part)
    x += p.fontMetrics().horizontalAdvance(part)
text(1050, 626, "background: AI-generated (FLUX.1 schnell)", 11, "#5b6275")
p.end()
img.save("docs/hero.png")
print("saved docs/hero.png", img.width(), img.height())

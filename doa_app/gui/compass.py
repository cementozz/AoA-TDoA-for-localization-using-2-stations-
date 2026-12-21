"""Full-circle direction display showing BOTH angle candidates of the 2-antenna array."""

from __future__ import annotations

import math

from pyqtgraph.Qt import QtCore, QtGui, QtWidgets


class CompassWidget(QtWidgets.QWidget):
    """
    Top view of the array. The antenna baseline runs left-right through the centre:
    ANT 1 (left), ANT 2 (right). 0 deg = broadside FRONT (up), positive angles go right
    (toward ANT 2), 180 deg = broadside BACK (down).

    A 2-element array only measures sin(theta), so every measurement has two candidates
    that are mirror images about the baseline:
        front candidate  theta          (solid green needle)
        back candidate   180 - theta    (dashed green needle)
    The calibration decides which side is called "front" (the side where the transmitter
    stood at 0 deg). External information (a second station, TDOA, ...) is needed to pick one.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.angle = None          # front candidate (deg)
        self.music = None          # MUSIC peak (deg, front half)
        self.trail: list[float] = []
        self.valid = False
        self.setMinimumSize(300, 300)

    def set_angle(self, angle, music=None, valid=True):
        self.angle, self.music, self.valid = angle, music, valid
        if angle is not None and valid:
            self.trail.append(angle)
            self.trail = self.trail[-40:]
        self.update()

    @staticmethod
    def _pt(cx, cy, r, deg):
        t = math.radians(deg)
        return QtCore.QPointF(cx + r * math.sin(t), cy - r * math.cos(t))

    def paintEvent(self, ev):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        w, h = self.width(), self.height()
        pal = self.palette()
        fg = pal.color(QtGui.QPalette.Text)
        p.fillRect(self.rect(), pal.color(QtGui.QPalette.Base))

        r = min(w, h) / 2 - 34
        cx, cy = w / 2, h / 2

        # front half (where the calibration was done) lightly shaded, back half grey
        rect = QtCore.QRectF(cx - r, cy - r, 2 * r, 2 * r)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QColor(63, 167, 255, 22))
        p.drawPie(rect, 0, 180 * 16)
        p.setBrush(QtGui.QColor(139, 155, 171, 12))
        p.drawPie(rect, 180 * 16, 180 * 16)
        p.setBrush(QtGui.QColor(46, 204, 113, 18))          # reliable zone +/-60 deg (front)
        p.drawPie(rect, 30 * 16, 120 * 16)
        p.setPen(QtGui.QPen(QtGui.QColor(90, 105, 119), 1.5))
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawEllipse(rect)
        for frac in (0.33, 0.66):
            p.setPen(QtGui.QPen(QtGui.QColor(128, 128, 128, 90), 1, QtCore.Qt.DotLine))
            rr = r * frac
            p.drawEllipse(QtCore.QRectF(cx - rr, cy - rr, 2 * rr, 2 * rr))

        # ticks + labels every 30 deg
        font = p.font()
        font.setPointSize(8)
        p.setFont(font)
        for a in range(-180, 180, 15):
            major = a % 30 == 0
            p.setPen(QtGui.QPen(fg, 1))
            p.drawLine(self._pt(cx, cy, r - (9 if major else 4), a), self._pt(cx, cy, r, a))
            if major:
                q = self._pt(cx, cy, r + 15, a)
                lab = "180" if a == -180 else (f"{a:+d}" if a else "0")
                p.drawText(QtCore.QRectF(q.x() - 18, q.y() - 8, 36, 16), QtCore.Qt.AlignCenter, lab)
        p.setPen(QtGui.QPen(QtGui.QColor(128, 128, 128), 1))
        p.drawText(QtCore.QRectF(cx - 40, cy - r * 0.55 - 8, 80, 16), QtCore.Qt.AlignCenter, "FRONT")
        p.drawText(QtCore.QRectF(cx - 40, cy + r * 0.55 - 8, 80, 16), QtCore.Qt.AlignCenter, "BACK")

        # baseline (end-fire axis) + antennas
        p.setPen(QtGui.QPen(QtGui.QColor(128, 128, 128, 120), 1, QtCore.Qt.DashLine))
        p.drawLine(QtCore.QPointF(cx - r, cy), QtCore.QPointF(cx + r, cy))
        d = r * 0.2
        p.setPen(QtGui.QPen(fg, 3))
        p.drawLine(QtCore.QPointF(cx - d, cy), QtCore.QPointF(cx + d, cy))
        p.setBrush(QtGui.QColor(230, 120, 30))
        for sx, label in ((-d, "ANT 1"), (d, "ANT 2")):
            p.setPen(QtGui.QPen(fg, 1))
            p.drawEllipse(QtCore.QPointF(cx + sx, cy), 5, 5)
            p.drawText(QtCore.QRectF(cx + sx - 30, cy + 7, 60, 14), QtCore.Qt.AlignCenter, label)

        # trail (front candidates)
        for i, a in enumerate(self.trail[:-1]):
            alpha = int(20 + 120 * i / max(1, len(self.trail)))
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor(60, 130, 200, alpha))
            p.drawEllipse(self._pt(cx, cy, r * 0.92, a), 3, 3)

        # the two candidate needles
        if self.angle is not None:
            col = QtGui.QColor(46, 204, 113) if self.valid else QtGui.QColor(139, 155, 171)
            front = self.angle
            back = 180.0 - self.angle
            p.setPen(QtGui.QPen(col, 4, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
            p.drawLine(QtCore.QPointF(cx, cy), self._pt(cx, cy, r * 0.95, front))
            pen = QtGui.QPen(col, 3, QtCore.Qt.DashLine, QtCore.Qt.RoundCap)
            p.setPen(pen)
            p.drawLine(QtCore.QPointF(cx, cy), self._pt(cx, cy, r * 0.95, back))
            p.setPen(QtGui.QPen(col, 1))
            p.setBrush(col)
            p.drawEllipse(QtCore.QPointF(cx, cy), 6, 6)
            for ang, tag in ((front, "1"), (back, "2")):
                q = self._pt(cx, cy, r * 0.72, ang)
                p.setBrush(pal.color(QtGui.QPalette.Base))
                p.setPen(QtGui.QPen(col, 2))
                p.drawEllipse(q, 9, 9)
                p.drawText(QtCore.QRectF(q.x() - 9, q.y() - 9, 18, 18), QtCore.Qt.AlignCenter, tag)
        if self.music is not None and self.valid:
            p.setPen(QtGui.QPen(QtGui.QColor(200, 60, 60), 2))
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawEllipse(self._pt(cx, cy, r * 0.84, self.music), 6, 6)
        p.end()

# -*- coding: utf-8 -*-
"""A small live-location map for the Phone page (v5.9.1): OpenStreetMap tiles, drag to move, wheel to zoom, double-click to zoom in.

v5.9.5 (after the user's mockup): satellite photos with roads and place names (Esri World Imagery + reference layers) by default,
white round pins with the device's icon, and round buttons on the map (show me · show everyone · satellite/street map).

Markers: the PC, the phone (from its live "loc" frames or a fresh request) and everyone in the live location group (end-to-end encrypted
through the JARVIS Server - only map pictures come from the tile server). Tiles load on worker threads; decoding happens on the GUI thread.
"""
import math
import threading
import time

from PyQt5.QtCore import QPointF, QRectF, QSize, Qt, pyqtSignal, pyqtSlot
from PyQt5.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen
from PyQt5.QtWidgets import QToolButton, QVBoxLayout, QWidget

TILE = 256.0
UA = {"User-Agent": "JARVIS-Desktop/5.9 (personal assistant; live location map)"}


def lon_x(lon):
    return (lon + 180.0) / 360.0


def lat_y(lat):
    r = math.radians(max(-85.0, min(85.0, lat)))
    return (1 - math.log(math.tan(r) + 1 / math.cos(r)) / math.pi) / 2


def distance_m(a_lat, a_lon, b_lat, b_lon):
    r = 6371000.0
    d_lat, d_lon = math.radians(b_lat - a_lat), math.radians(b_lon - a_lon)
    h = math.sin(d_lat / 2) ** 2 + math.cos(math.radians(a_lat)) * math.cos(math.radians(b_lat)) * math.sin(d_lon / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


class LiveMap(QWidget):
    tileArrived = pyqtSignal(str, bytes)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(320)
        self.setMouseTracking(True)
        self.zoom, self.cx, self.cy = 3.0, 0.5, 0.42
        self.markers = []                    # dicts: name, lat, lon, acc, color, sub
        self._tiles, self._loading, self._failed = {}, set(), {}
        self._drag = None
        self._fitted = False
        self.tileArrived.connect(self._on_tile)
        from Backend.core import Config
        self.style = Config.get("MapStyle", "satellite")
        # round white buttons in the top-right corner, like the mockup
        from Frontend.GUI import icons
        self._ctl = QWidget(self)
        lay = QVBoxLayout(self._ctl); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(10)
        for icon, tip, fn in (("navigation", "Show my phone", self._show_me), ("rotate-ccw", "Show everyone", self.refit),
                              ("layers", "Satellite or street map", self._toggle_style)):
            b = QToolButton(); b.setIcon(icons.icon(icon, "#14181C", 18)); b.setIconSize(QSize(18, 18)); b.setFixedSize(40, 40)
            b.setToolTip(tip); b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet("QToolButton{background:rgba(255,255,255,240);border:none;border-radius:20px}QToolButton:hover{background:white}")
            b.clicked.connect(fn); lay.addWidget(b)
        self._ctl.adjustSize()

    # ------------------------------------------------------------------ data
    def set_markers(self, markers):
        self.markers = [m for m in markers if m.get("lat") is not None and m.get("lon") is not None]
        if not self._fitted:
            self.fit()
        self.update()

    def fit(self):
        if not self.markers or self.width() < 10:
            return
        xs = [lon_x(m["lon"]) for m in self.markers]
        ys = [lat_y(m["lat"]) for m in self.markers]
        self.cx, self.cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
        sx, sy = max(1e-9, max(xs) - min(xs)), max(1e-9, max(ys) - min(ys))
        z = min(math.log2(self.width() * 0.6 / (sx * TILE)), math.log2(self.height() * 0.55 / (sy * TILE)))
        self.zoom = max(3.0, min(15.5, z))             # not closer than a few streets, even when everyone is in one building
        if any(m.get("icon") for m in self.markers):
            self.cy -= 24 / self._world()          # pins stand ~48 px above their spot: move the view up by half of that
        self._fitted = True
        self.update()

    # ------------------------------------------------------------------ buttons
    def refit(self):
        self._fitted = False
        self.fit()
        self.update()

    def _show_me(self):
        m = next((m for m in self.markers if m.get("icon") == "smartphone"), None) or (self.markers[0] if self.markers else None)
        if m:
            self.cx, self.cy, self.zoom, self._fitted = lon_x(m["lon"]), lat_y(m["lat"]), 17.0, True
            self.update()

    def _toggle_style(self):
        from Backend.core import Config
        self.style = "map" if self.style != "map" else "satellite"
        try:
            Config.save({"MapStyle": self.style})
        except Exception:
            pass
        self.update()

    def _layers(self):
        return ["osm"] if self.style == "map" else ["sat", "roads", "labels"]

    @staticmethod
    def _url(layer, z, x, y):
        base = "https://server.arcgisonline.com/ArcGIS/rest/services/"
        return {"sat": f"{base}World_Imagery/MapServer/tile/{z}/{y}/{x}",
                "roads": f"{base}Reference/World_Transportation/MapServer/tile/{z}/{y}/{x}",
                "labels": f"{base}Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}"}.get(layer, f"https://tile.openstreetmap.org/{z}/{x}/{y}.png")

    def resizeEvent(self, e):
        self._ctl.move(self.width() - self._ctl.width() - 12, 12)
        super().resizeEvent(e)
        if not self._fitted:
            self.fit()

    # ------------------------------------------------------------------ input
    def _world(self):
        return TILE * 2 ** self.zoom

    def mousePressEvent(self, e):
        self._drag = (e.pos(), self.cx, self.cy)

    def mouseMoveEvent(self, e):
        if self._drag and e.buttons() & Qt.LeftButton:
            p0, cx, cy = self._drag
            w = self._world()
            self.cx = (cx - (e.pos().x() - p0.x()) / w) % 1.0
            self.cy = max(0.0, min(1.0, cy - (e.pos().y() - p0.y()) / w))
            self._fitted = True
            self.update()

    def mouseReleaseEvent(self, e):
        self._drag = None

    def _zoom_at(self, fx, fy, dz):
        w = self._world()
        wx, wy = self.cx + (fx - self.width() / 2) / w, self.cy + (fy - self.height() / 2) / w
        self.zoom = max(2.0, min(19.0, self.zoom + dz))
        w2 = self._world()
        self.cx, self.cy = wx - (fx - self.width() / 2) / w2, max(0.0, min(1.0, wy - (fy - self.height() / 2) / w2))
        self._fitted = True
        self.update()

    def wheelEvent(self, e):
        self._zoom_at(e.pos().x(), e.pos().y(), e.angleDelta().y() / 240.0)

    def mouseDoubleClickEvent(self, e):
        self._zoom_at(e.pos().x(), e.pos().y(), 1.0)

    # ------------------------------------------------------------------ tiles
    def _tile(self, layer, z, x, y):
        key = f"{layer}/{z}/{x}/{y}"
        if key in self._tiles:
            return self._tiles[key]
        if key in self._loading or self._failed.get(key, 0) > time.time():
            return None
        self._loading.add(key)

        def work():
            data = b""
            try:
                import requests
                r = requests.get(self._url(layer, z, x, y), headers=UA, timeout=10)
                if r.status_code == 200:
                    data = r.content
            except Exception:
                data = b""
            try:
                self.tileArrived.emit(key, data)
            except RuntimeError:
                pass                                 # the widget is gone
        threading.Thread(target=work, daemon=True).start()
        return None

    @pyqtSlot(str, bytes)
    def _on_tile(self, key, data):
        self._loading.discard(key)
        img = QImage.fromData(data) if data else QImage()
        if img.isNull():
            self._failed[key] = time.time() + 15
            return
        if len(self._tiles) > 900:
            self._tiles.clear()
        self._tiles[key] = img
        self.update()

    def _screen(self, lat, lon):
        w = self._world()
        dx = lon_x(lon) - self.cx
        if dx > 0.5:
            dx -= 1
        elif dx < -0.5:
            dx += 1
        return QPointF(self.width() / 2 + dx * w, self.height() / 2 + (lat_y(lat) - self.cy) * w)

    def _spread(self):
        """Pins closer than a pin's width are fanned out side by side; each still points at its own spot. id(marker) → x offset."""
        pins = [(m, self._screen(m["lat"], m["lon"])) for m in self.markers if m.get("icon")]
        out, done, gap = {}, set(), 46.0
        for m, c in pins:
            if id(m) in done:
                continue
            grp = [(o, q) for o, q in pins if id(o) not in done and math.hypot(q.x() - c.x(), q.y() - c.y()) < gap]
            if len(grp) < 2:
                continue
            for i, (o, _) in enumerate(grp):
                out[id(o)] = (i - (len(grp) - 1) / 2) * gap
                done.add(id(o))
        return out

    def _badge(self, p, m, dx=0.0):
        """The mockup's pin: white disc, dark ring, the device icon in the accent colour, a point down to the exact spot."""
        from Frontend.GUI import icons
        spot = self._screen(m["lat"], m["lon"])
        c = QPointF(spot.x() + dx, spot.y())
        r = 19.0
        cy = c.y() - r - 7 - (6 if dx else 0)
        ring = QColor(16, 52, 48)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 90)); p.drawEllipse(QPointF(c.x(), cy + 2.5), r + 3, r + 3)
        tip = QPainterPath(); tip.moveTo(c.x() - 6, cy + r); tip.lineTo(c.x() + 6, cy + r); tip.lineTo(spot.x(), spot.y() - 1.5); tip.closeSubpath()
        p.setBrush(ring); p.drawPath(tip); p.drawEllipse(QPointF(c.x(), cy), r + 3, r + 3)
        p.setBrush(QColor("white")); p.drawEllipse(QPointF(c.x(), cy), r, r)
        p.drawEllipse(spot, 3.6, 3.6); p.setBrush(ring); p.drawEllipse(spot, 2.4, 2.4)
        pm = icons.pixmap(m["icon"], m.get("color", "#22D3EE"), 20)
        p.drawPixmap(QRectF(c.x() - 10, cy - 10, 20, 20), pm, QRectF(pm.rect()))

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        sat = self.style != "map"
        p.fillRect(self.rect(), QColor(28, 34, 30) if sat else QColor(14, 22, 36))
        z = max(2, min(19, int(math.floor(self.zoom))))
        n = 1 << z
        tpx = TILE * 2 ** (self.zoom - z)
        left = self.width() / 2 - self.cx * n * tpx
        top = self.height() / 2 - self.cy * n * tpx
        for ty in range(max(0, int(math.floor(-top / tpx))), min(n - 1, int(math.floor((self.height() - top) / tpx))) + 1):
            for tx in range(int(math.floor(-left / tpx)), int(math.floor((self.width() - left) / tpx)) + 1):
                for layer in self._layers():
                    img = self._tile(layer, z, tx % n, ty)
                    if img is not None:
                        p.drawImage(QRectF(left + tx * tpx, top + ty * tpx, tpx + 0.5, tpx + 0.5), img)
        if not sat:
            p.fillRect(self.rect(), QColor(4, 10, 22, 60))
        spread = self._spread()
        for m in self.markers:
            if m.get("icon"):
                self._badge(p, m, spread.get(id(m), 0.0))
                continue
            c = self._screen(m["lat"], m["lon"])
            col = QColor(m.get("color", "#22D3EE"))
            acc = float(m.get("acc") or 0)
            r = acc / (40075016.0 * math.cos(math.radians(m["lat"]))) * self._world()
            if 10 < r < self.width() * 2:
                fill = QColor(col); fill.setAlpha(34)
                p.setBrush(fill); p.setPen(QPen(QColor(col.red(), col.green(), col.blue(), 100), 1))
                p.drawEllipse(c, r, r)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 70)); p.drawEllipse(c + QPointF(0, 2), 13, 13)
            p.setBrush(QColor("white")); p.drawEllipse(c, 13, 13)
            p.setBrush(col); p.drawEllipse(c, 10.5, 10.5)
            p.setPen(QColor("white")); p.setFont(QFont("Segoe UI", 8, QFont.Bold))
            p.drawText(QRectF(c.x() - 10, c.y() - 10, 20, 20), Qt.AlignCenter, (m.get("name") or "?")[:1].upper())
            label = m.get("name", "")
            p.setFont(QFont("Segoe UI", 8, QFont.DemiBold))
            tw = p.fontMetrics().horizontalAdvance(label) + 14
            tag = QRectF(c.x() - tw / 2, c.y() - 38, tw, 20)
            p.setPen(Qt.NoPen); p.setBrush(QColor(16, 24, 40, 235)); p.drawRoundedRect(tag, 10, 10)
            p.setPen(QColor("#EAF1FF")); p.drawText(tag, Qt.AlignCenter, label)
        p.setFont(QFont("Segoe UI", 7))
        attr = "Esri, Maxar, Earthstar Geographics" if sat else "© OpenStreetMap contributors"
        aw = p.fontMetrics().horizontalAdvance(attr) + 10
        p.fillRect(QRectF(self.width() - aw, self.height() - 16, aw, 16), QColor(255, 255, 255, 170))
        p.setPen(QColor(40, 44, 52))
        p.drawText(QRectF(self.width() - aw, self.height() - 16, aw - 5, 16), Qt.AlignVCenter | Qt.AlignRight, attr)
        p.end()

"""Shared window pieces: picture grids, thumbnails and small helpers."""
from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import threading
from collections import OrderedDict
from pathlib import Path

from PySide6.QtCore import (QAbstractListModel, QModelIndex, QObject, QRunnable, QSize, Qt,
                            QThreadPool, QUrl, Signal)
from PySide6.QtGui import (QColor, QDesktopServices, QGuiApplication, QImage, QImageReader,
                           QPainter, QPainterPath, QPixmap)
from PySide6.QtWidgets import QAbstractItemView, QInputDialog, QListView, QMessageBox, QWidget

from . import config

THUMB_PX = 220
FACE_PX = 120


# ------------------------------------------------------------------ helpers
def pixmap_from_jpeg(data: bytes | None, size: int = FACE_PX, round_: bool = False) -> QPixmap:
    pm = QPixmap()
    if data:
        pm.loadFromData(data, "JPG")
    if pm.isNull():
        pm = QPixmap(size, size)
        pm.fill(QColor("#9aa0a6"))
    pm = pm.scaled(size, size, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
    if round_:
        out = QPixmap(size, size)
        out.fill(Qt.transparent)
        p = QPainter(out)
        p.setRenderHint(QPainter.Antialiasing)
        path = QPainterPath()
        path.addEllipse(0, 0, size, size)
        p.setClipPath(path)
        p.drawPixmap(0, 0, pm)
        p.end()
        return out
    return pm


def open_file(path: str) -> None:
    QDesktopServices.openUrl(QUrl.fromLocalFile(path))


def show_in_folder(path: str) -> None:
    path = os.path.normpath(path)
    if sys.platform == "win32":
        subprocess.Popen(["explorer", "/select,", path])
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", path])
    else:
        QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(path)))


def copy_text(text: str) -> None:
    QGuiApplication.clipboard().setText(text)


def ask_person(parent: QWidget, title: str, label: str, names: list[str], current: str = "") -> str | None:
    """Pick an existing name or type a new one."""
    items = sorted(names, key=str.lower)
    idx = items.index(current) if current in items else -1
    text, ok = QInputDialog.getItem(parent, title, label, items, max(idx, 0) if items else 0, True)
    if not ok:
        return None
    text = " ".join(str(text).split())
    if not text:
        QMessageBox.information(parent, title, "Please type a name.")
        return None
    return text


def confirm(parent: QWidget, title: str, text: str, yes: str = "Yes") -> bool:
    box = QMessageBox(QMessageBox.Question, title, text, parent=parent)
    y = box.addButton(yes, QMessageBox.AcceptRole)
    box.addButton("Cancel", QMessageBox.RejectRole)
    box.exec()
    return box.clickedButton() is y


# ------------------------------------------------------------------ thumbnails
class _Emitter(QObject):
    done = Signal(str, QImage)


class _ThumbJob(QRunnable):
    def __init__(self, path: str, cache_file: Path, emitter: _Emitter):
        super().__init__()
        self.path, self.cache_file, self.emitter = path, cache_file, emitter

    def run(self):
        img = QImage()
        try:
            if self.cache_file.is_file():
                img = QImage(str(self.cache_file))
            if img.isNull():
                img = self._make()
                if not img.isNull():
                    img.save(str(self.cache_file), "JPG", 85)
        except Exception:
            img = QImage()
        self.emitter.done.emit(self.path, img)

    def _make(self) -> QImage:
        reader = QImageReader(self.path)
        reader.setAutoTransform(True)
        size = reader.size()
        if size.isValid() and size.width() > 0:
            size.scale(THUMB_PX * 2, THUMB_PX * 2, Qt.KeepAspectRatio)
            reader.setScaledSize(size)
        img = reader.read()
        if img.isNull():                    # HEIC and friends: use Pillow
            from PIL import Image, ImageOps
            from . import engine  # noqa: F401  (registers the HEIC reader)
            with Image.open(self.path) as im:
                im.draft("RGB", (THUMB_PX * 2, THUMB_PX * 2))
                im = ImageOps.exif_transpose(im).convert("RGB")
                im.thumbnail((THUMB_PX * 2, THUMB_PX * 2))
                data = im.tobytes()
                img = QImage(data, im.width, im.height, im.width * 3, QImage.Format_RGB888).copy()
        if img.isNull():
            return img
        return img.scaled(THUMB_PX, THUMB_PX, Qt.KeepAspectRatio, Qt.SmoothTransformation)


class ThumbCache(QObject):
    ready = Signal(str)

    def __init__(self, parent=None, max_items: int = 3000):
        super().__init__(parent)
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(max(2, min(6, (os.cpu_count() or 4))))
        self.mem: OrderedDict[str, QPixmap] = OrderedDict()
        self.max_items = max_items
        self.pending: set[str] = set()
        self.emitter = _Emitter()
        self.emitter.done.connect(self._done, Qt.QueuedConnection)
        self.placeholder = QPixmap(THUMB_PX, THUMB_PX)
        self.placeholder.fill(QColor(128, 128, 128, 40))
        self.broken = QPixmap(THUMB_PX, THUMB_PX)
        self.broken.fill(QColor(200, 80, 80, 60))
        self._lock = threading.Lock()

    def _cache_file(self, path: str) -> Path:
        try:
            st = os.stat(path)
            key = f"{path}|{st.st_mtime_ns}|{st.st_size}"
        except OSError:
            key = path
        return config.THUMB_DIR / (hashlib.sha1(key.encode("utf-8", "replace")).hexdigest() + ".jpg")

    def get(self, path: str) -> QPixmap:
        pm = self.mem.get(path)
        if pm is not None:
            self.mem.move_to_end(path)
            return pm
        if path not in self.pending:
            self.pending.add(path)
            self.pool.start(_ThumbJob(path, self._cache_file(path), self.emitter))
        return self.placeholder

    def _done(self, path: str, img: QImage) -> None:
        self.pending.discard(path)
        self.mem[path] = QPixmap.fromImage(img) if not img.isNull() else self.broken
        while len(self.mem) > self.max_items:
            self.mem.popitem(last=False)
        self.ready.emit(path)


# ------------------------------------------------------------------ list models
class PhotoModel(QAbstractListModel):
    """Photos as thumbnails. Each row: (photo id, path)."""

    def __init__(self, thumbs: ThumbCache, parent=None):
        super().__init__(parent)
        self.rows: list[tuple[int, str]] = []
        self.index_of: dict[str, int] = {}
        self.thumbs = thumbs
        thumbs.ready.connect(self._thumb_ready)

    def set_rows(self, rows: list[tuple[int, str]]) -> None:
        self.beginResetModel()
        self.rows = rows
        self.index_of = {p: i for i, (_id, p) in enumerate(rows)}
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        pid, path = self.rows[index.row()]
        if role == Qt.DecorationRole:
            return self.thumbs.get(path)
        if role == Qt.ToolTipRole:
            return path
        if role == Qt.UserRole:
            return pid
        if role == Qt.UserRole + 1:
            return path
        return None

    def _thumb_ready(self, path: str) -> None:
        i = self.index_of.get(path)
        if i is not None:
            idx = self.index(i)
            self.dataChanged.emit(idx, idx, [Qt.DecorationRole])


class FaceModel(QAbstractListModel):
    """Face pictures. Each row: (face id, jpeg bytes, photo path, caption)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows: list[tuple[int, bytes, str, str]] = []
        self.cache: dict[int, QPixmap] = {}

    def set_rows(self, rows) -> None:
        self.beginResetModel()
        self.rows = list(rows)
        self.cache = {}
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        fid, crop, path, caption = self.rows[index.row()]
        if role == Qt.DecorationRole:
            pm = self.cache.get(fid)
            if pm is None:
                pm = self.cache[fid] = pixmap_from_jpeg(crop, FACE_PX)
            return pm
        if role == Qt.DisplayRole:
            return caption or None
        if role == Qt.ToolTipRole:
            return path
        if role == Qt.UserRole:
            return fid
        if role == Qt.UserRole + 1:
            return path
        return None


class PeopleModel(QAbstractListModel):
    """People as round face pictures with a name and a photo count."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows: list[dict] = []

    def set_rows(self, rows: list[dict]) -> None:
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        r = self.rows[index.row()]
        if role == Qt.DecorationRole:
            if "pm" not in r:
                r["pm"] = pixmap_from_jpeg(r["crop"], FACE_PX, round_=True)
            return r["pm"]
        if role == Qt.DisplayRole:
            n = r["photos"]
            text = f"{r['name']}\n{n:,} photo{'s' if n != 1 else ''}"
            if r.get("suggestions"):
                text += f" · {r['suggestions']} to check"
            return text
        if role == Qt.ToolTipRole:
            return r["name"]
        if role == Qt.UserRole:
            return r["id"]
        return None


def make_grid(kind: str, parent=None) -> QListView:
    """A scrolling grid of pictures. kind: photo, face or person."""
    v = QListView(parent)
    v.setViewMode(QListView.IconMode)
    v.setResizeMode(QListView.Adjust)
    v.setMovement(QListView.Static)
    v.setUniformItemSizes(True)
    v.setLayoutMode(QListView.Batched)
    v.setBatchSize(300)
    v.setWordWrap(True)
    v.setSpacing(6)
    v.setSelectionMode(QAbstractItemView.ExtendedSelection)
    v.setContextMenuPolicy(Qt.CustomContextMenu)
    v.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
    if kind == "photo":
        v.setIconSize(QSize(THUMB_PX, THUMB_PX))
        v.setGridSize(QSize(THUMB_PX + 12, THUMB_PX + 12))
    elif kind == "face":
        v.setIconSize(QSize(FACE_PX, FACE_PX))
        v.setGridSize(QSize(FACE_PX + 14, FACE_PX + 34))
    else:
        v.setIconSize(QSize(FACE_PX, FACE_PX))
        v.setGridSize(QSize(FACE_PX + 50, FACE_PX + 62))
        v.setSelectionMode(QAbstractItemView.SingleSelection)
    return v


def selected_values(view: QListView, role=Qt.UserRole) -> list:
    return [i.data(role) for i in sorted(view.selectionModel().selectedIndexes(), key=lambda i: i.row())]


def all_values(view: QListView, role=Qt.UserRole) -> list:
    m = view.model()
    return [m.index(r, 0).data(role) for r in range(m.rowCount())]


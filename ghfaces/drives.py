"""Choosing a whole drive to scan, such as D:, a USB drive, or the
Google Drive that Google Drive for Desktop adds to This PC."""
from __future__ import annotations

from PySide6.QtCore import QStorageInfo, Qt
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QLabel, QListWidget, QListWidgetItem,
                               QStyle, QVBoxLayout)


def _size(n: int) -> str:
    for unit in ("bytes", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:,.0f} {unit}" if unit == "bytes" else f"{n:,.1f} {unit}"
        n /= 1024
    return ""


def list_drives() -> list[dict]:
    """The drives this computer can read right now, largest first."""
    out = []
    seen = set()
    for v in QStorageInfo.mountedVolumes():
        if not v.isValid() or not v.isReady():
            continue
        root = v.rootPath()
        fs = bytes(v.fileSystemType()).decode(errors="ignore").lower()
        if root in seen or fs in {"tmpfs", "devtmpfs", "proc", "sysfs", "overlay", "squashfs"}:
            continue
        seen.add(root)
        name = v.displayName() or root
        total = v.bytesTotal()
        used = max(0, total - v.bytesAvailable())
        is_gdrive = "google drive" in (v.name() + " " + name).lower()
        out.append({"root": root, "name": name, "total": total, "used": used, "google": is_gdrive})
    out.sort(key=lambda d: d["root"].lower())
    return out


def describe(d: dict) -> str:
    root = d["root"].rstrip("/\\") or d["root"]
    label = d["name"] if d["name"] and d["name"].rstrip("/\\") != root else ""
    text = f"{root}\\  {label}" if root.endswith(":") else f"{root}  {label}"
    if d["total"]:
        text += f"   ({_size(d['used'])} used of {_size(d['total'])})"
    if d["google"] and "google drive" not in label.lower():
        text += "   Google Drive"
    return text


class DrivePicker(QDialog):
    """Lists the drives; returns the chosen drive's root folder."""

    def __init__(self, parent=None, drives: list[dict] | None = None):
        super().__init__(parent)
        self.setWindowTitle("Scan a whole drive")
        self.setMinimumWidth(520)
        lay = QVBoxLayout(self)
        intro = QLabel(
            "GH Faces will look through every folder on the drive you choose and find the faces "
            "in its photos. Windows, program and app folders are skipped.\n\n"
            "A big drive can take a while. You can stop the scan at any time, and the next scan "
            "carries on where it stopped. Your photos stay where they are.")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        self.list = QListWidget()
        icon = self.style().standardIcon(QStyle.SP_DriveHDIcon)
        for d in (drives if drives is not None else list_drives()):
            it = QListWidgetItem(icon, describe(d))
            it.setData(Qt.UserRole, d["root"])
            self.list.addItem(it)
        lay.addWidget(self.list, 1)
        note = QLabel("Google Drive shows here when Google Drive for Desktop is installed. Files kept "
                      "online only are downloaded while GH Faces reads them, so that drive is slower.")
        note.setWordWrap(True)
        note.setStyleSheet("color: palette(placeholder-text);")
        lay.addWidget(note)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Ok).setText("Scan this drive")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        lay.addWidget(self.buttons)
        self.list.itemDoubleClicked.connect(lambda _it: self.accept())
        self.list.itemSelectionChanged.connect(self._sync)
        if self.list.count():
            self.list.setCurrentRow(0)
        self._sync()

    def _sync(self) -> None:
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(bool(self.list.selectedItems()))

    def chosen(self) -> str | None:
        items = self.list.selectedItems()
        return items[0].data(Qt.UserRole) if items else None

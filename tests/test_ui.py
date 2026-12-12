"""Drives the real window with a stand-in face finder, the way a person
would: add a folder, scan, name a group, open the album, fix a face.
Saves screenshots to SCREENS_DIR if that is set."""
from __future__ import annotations

import io
import os
import sys
import time
import zlib
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

COLORS = {"ana": (231, 160, 120), "ben": (120, 170, 220), "cara": (180, 140, 210), "dan": (140, 200, 150)}
BASE = {n: np.random.default_rng(i).normal(size=128) for i, n in enumerate(COLORS)}


def face_jpeg(name: str, seed: int) -> bytes:
    img = Image.new("RGB", (160, 160), (235, 235, 235))
    d = ImageDraw.Draw(img)
    c = COLORS[name]
    jitter = seed % 20
    d.ellipse((30 + jitter // 4, 22, 130, 138), fill=c)
    d.ellipse((58, 64, 70, 76), fill=(40, 40, 40))
    d.ellipse((92, 64, 104, 76), fill=(40, 40, 40))
    d.arc((60, 80, 102, 114), 20, 160, fill=(80, 40, 40), width=4)
    d.text((64, 140), name.title(), fill=(60, 60, 60))
    buf = io.BytesIO()
    img.save(buf, "JPEG")
    return buf.getvalue()


class FakeEngine:
    def analyze(self, path):
        stem = Path(path).stem
        names = stem.split("_")[0].split("+")
        faces = []
        for i, n in enumerate(names):
            seed = zlib.crc32(f"{stem}|{n}".encode())
            v = BASE[n] / np.linalg.norm(BASE[n]) + np.random.default_rng(seed).normal(size=128) * 0.055
            faces.append({"x": 20 + 120 * i, "y": 30, "w": 100, "h": 100, "score": 0.97,
                          "emb": (v / np.linalg.norm(v)).astype(np.float32), "crop": face_jpeg(n, seed)})
        return {"width": 640, "height": 480, "taken": None, "faces": faces}


def make_photo(path: Path, names: list[str]) -> None:
    img = Image.new("RGB", (640, 480), (90, 120, 150))
    d = ImageDraw.Draw(img)
    for i, n in enumerate(names):
        d.ellipse((60 + 200 * i, 120, 220 + 200 * i, 300), fill=COLORS[n])
    img.save(path, "JPEG")


def wait(app, cond, timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    raise AssertionError("timed out")


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("GHFACES_DATA", str(tmp_path / "data"))
    import importlib

    from ghfaces import config
    importlib.reload(config)
    from ghfaces import db, engine, main_window, pages, scanner, ui_common, updater  # noqa: F401
    for m in (ui_common, scanner, updater, pages, main_window):
        importlib.reload(m)
    monkeypatch.setattr(engine, "FaceEngine", FakeEngine)
    monkeypatch.setattr(engine, "models_ready", lambda: True)
    config.ensure_dirs()
    config.save_settings({"check_updates": False, "auto_scan": False})
    photos = tmp_path / "My Pictures"
    (photos / "Family").mkdir(parents=True)
    (photos / "Church").mkdir(parents=True)
    for i in range(7):
        make_photo(photos / "Family" / f"ana_{i}.jpg", ["ana"])
    for i in range(5):
        make_photo(photos / "Church" / f"ben_{i}.jpg", ["ben"])
    for i in range(3):
        make_photo(photos / "Family" / f"ana+ben_{i}.jpg", ["ana", "ben"])
    for i in range(4):
        make_photo(photos / "Church" / f"cara_{i}.jpg", ["cara"])
    make_photo(photos / "Church" / "dan_0.jpg", ["dan"])
    return photos, main_window


def shot(win, name):
    out = os.environ.get("SCREENS_DIR")
    if out:
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        end = time.time() + 1.5
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)
        Path(out).mkdir(parents=True, exist_ok=True)
        win.grab().save(str(Path(out) / f"{name}.png"))


def test_whole_flow(env):
    photos, main_window = env
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    win = main_window.MainWindow()
    win.resize(1180, 760)
    win.show()
    app.processEvents()
    assert win.stack.currentWidget() is win.welcome
    shot(win, "1-welcome")

    # the drive picker lists drives and hands back the chosen one's root
    from ghfaces import drives
    assert isinstance(drives.list_drives(), list)
    fake = [{"root": "C:/", "name": "Windows", "total": 512 * 2**30, "used": 300 * 2**30, "google": False},
            {"root": "D:/", "name": "Photos", "total": 2 * 2**40, "used": 1.2 * 2**40, "google": False},
            {"root": "G:/", "name": "Google Drive", "total": 15 * 2**30, "used": 9 * 2**30, "google": True}]
    dlg = drives.DrivePicker(win, fake)
    dlg.list.setCurrentRow(1)
    assert dlg.chosen() == "D:/"
    assert "Google Drive" in dlg.list.item(2).text()
    dlg.show()
    app.processEvents()
    out = os.environ.get("SCREENS_DIR")
    if out:
        time.sleep(0.3)
        app.processEvents()
        dlg.grab().save(str(Path(out) / "8-drive-picker.png"))
    dlg.close()

    # "Scan a whole drive": pick a drive (our test photos stand in for it) and scan
    class Picker:
        Accepted = 1
        def __init__(self, parent): pass
        def exec(self): return 1
        def chosen(self): return str(photos)
    monkey = main_window.DrivePicker
    main_window.DrivePicker = Picker
    try:
        win.add_drive()
    finally:
        main_window.DrivePicker = monkey
    wait(app, lambda: win.job is not None and not win.job.isRunning() and win.act_scan.isEnabled())
    app.processEvents()
    c = win.lib.counts()
    assert c["photos"] == 20 and c["faces"] == 23
    un = win.unnamed
    assert un.groups.count() == 4            # ana, ben, cara + "seen once"
    shot(win, "2-unnamed")

    # name the first group "Ana"
    un.groups.setCurrentRow(0)
    assert un.model.rowCount() == 10
    un.name_edit.setText("Ana")
    un.b_name.click()
    wait(app, lambda: not win.job.isRunning() and not win.regroup_timer.isActive() and win.act_scan.isEnabled(), 30)
    app.processEvents()
    assert un.groups.count() == 3

    # name Ben from a selection of faces only, then the rest by "Yes" suggestions/auto-matching
    un.groups.setCurrentRow(0)
    un.view.selectAll()
    un.name_edit.setText("Ben")
    un.b_name.click()
    wait(app, lambda: not win.regroup_timer.isActive() and win.act_scan.isEnabled() and not win.job.isRunning(), 30)

    # People page
    win.show_people()
    app.processEvents()
    names = [r["name"] for r in win.people.model.rows]
    assert names[:2] == ["Ana", "Ben"]
    shot(win, "3-people")

    # Ana's album, and photos of Ana with Ben
    ana = win.lib.person_by_name("ana")["id"]
    win.open_person(ana)
    app.processEvents()
    assert win.person.photo_model.rowCount() == 10
    shot(win, "4-person-photos")
    i = win.person.with_box.findText("Ana and Ben")
    win.person.with_box.setCurrentIndex(i)
    app.processEvents()
    assert win.person.photo_model.rowCount() == 3
    shot(win, "5-together")

    # a new photo of Ana arrives and goes straight to her album
    make_photo(photos / "Family" / "ana_new.jpg", ["ana"])
    win.start_scan()
    wait(app, lambda: not win.job.isRunning() and win.act_scan.isEnabled())
    app.processEvents()
    win.person.with_box.setCurrentIndex(0)
    app.processEvents()
    assert win.person.photo_model.rowCount() == 11
    assert win.banner.isVisible() and "Ana (1 photo)" in win.banner_text.text()
    shot(win, "11-added-banner")

    # fix a wrong face: "Not Ana"
    win.person.tabs.setCurrentIndex(1)
    win.person.face_view.setCurrentIndex(win.person.face_model.index(0))
    app.processEvents()
    shot(win, "6-person-faces")
    win.person.b_not.click()
    wait(app, lambda: not win.regroup_timer.isActive() and win.act_scan.isEnabled() and not win.job.isRunning(), 30)
    app.processEvents()
    assert win.person.face_model.rowCount() == 10

    # the photo files were never moved or copied
    assert sorted(p.name for p in photos.rglob("*.jpg")) == sorted(
        [f"ana_{i}.jpg" for i in range(7)] + [f"ben_{i}.jpg" for i in range(5)]
        + [f"ana+ben_{i}.jpg" for i in range(3)] + [f"cara_{i}.jpg" for i in range(4)]
        + ["dan_0.jpg", "ana_new.jpg"])

    win.nav.setCurrentRow(3)
    app.processEvents()
    shot(win, "7-folders")

    # Check for updates: with nothing newer, the button says so
    from ghfaces import config, updater
    from PySide6.QtWidgets import QMessageBox
    assert win.btn_update.isVisible() and win.btn_update.text() == "Check for updates"
    seen = {}

    def answer_box(button_text):
        box = QApplication.activeModalWidget()
        if not isinstance(box, QMessageBox):
            return QTimer.singleShot(100, lambda: answer_box(button_text))
        seen["text"] = box.text() + "\n" + box.informativeText()
        seen["buttons"] = [b.text() for b in box.buttons()]
        out = os.environ.get("SCREENS_DIR")
        if out:
            box.grab().save(str(Path(out) / "9-update.png"))
        for b in box.buttons():
            if b.text() == button_text:
                b.click()

    updater.check = lambda current=config.APP_VERSION: None
    QTimer.singleShot(100, lambda: answer_box("OK"))
    win.btn_update.click()
    wait(app, lambda: "latest version" in seen.get("text", ""), 10)

    # a newer version on GitHub: the button turns into "Update to …" and offers it
    seen.clear()
    updater.check = lambda current=config.APP_VERSION: {
        "version": "9.9.9", "size": 1, "url": "https://github.com/msaligumba-hub/ghfaces/releases/download/v9.9.9/x.exe",
        "notes": "New: a faster scan.\n\n**Windows:** download GHFaces-Setup-9.9.9.exe below and run it."}
    QTimer.singleShot(100, lambda: answer_box("Later"))
    win.btn_update.click()
    wait(app, lambda: "buttons" in seen, 10)
    app.processEvents()
    assert win.btn_update.text() == "⬆ Update to 9.9.9"
    assert "a faster scan" in seen["text"] and "download GHFaces-Setup" not in seen["text"]
    assert seen["buttons"][:2] == ["Update now", "Later"]
    shot(win, "10-update-button")
    win.close()

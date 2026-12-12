"""The main window: navigation on the left, screens on the right,
scan progress at the bottom."""
from __future__ import annotations

import threading
import traceback
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QAction, QIcon, QKeySequence
from PySide6.QtWidgets import (QFileDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMainWindow, QMessageBox, QProgressBar, QProgressDialog,
                               QPushButton, QSizePolicy, QStackedWidget, QStyle, QToolBar, QVBoxLayout,
                               QWidget)

from . import config, engine, scanner, updater
from .db import Library
from .drives import DrivePicker
from .pages import FoldersPage, HiddenPage, PeoplePage, PersonPage, UnnamedPage, WelcomePage
from .ui_common import ThumbCache, ask_person, confirm, open_file


class Job(QThread):
    """Runs scanning or regrouping in the background with its own
    connection to the library."""
    progress = Signal(str, int, int)
    finished_ok = Signal(str, object)
    failed = Signal(str, str)

    def __init__(self, kind: str, parent=None):
        super().__init__(parent)
        self.kind = kind
        self.stop = threading.Event()

    def run(self):
        lib = Library(config.DB_FILE)
        self.before = lib.album_photos()
        try:
            report = lambda msg, done, total: self.progress.emit(msg, done, total)  # noqa: E731
            if self.kind == "scan":
                res = scanner.full_scan(lib, engine.FaceEngine, self.stop, report)
            else:
                before = lib.album_photos()
                res = scanner.regroup(lib, report)
                res["added_to"] = lib.added_to_albums(before)
            self.finished_ok.emit(self.kind, res)
        except scanner.Stopped:
            res = {"stopped": True}
            try:
                scanner.regroup(lib)
                res["added_to"] = lib.added_to_albums(self.before)
            except Exception:
                pass
            self.finished_ok.emit(self.kind, res)
        except Exception as e:
            self.failed.emit(self.kind, f"{e}\n\n{traceback.format_exc()}")
        finally:
            lib.close()


class UpdateCheck(QThread):
    """Asks GitHub for the latest GH Faces release in the background."""
    done = Signal(object, str)      # (info or None, error text)

    def run(self):
        try:
            self.done.emit(updater.check(), "")
        except Exception as e:      # offline, or GitHub not reachable
            self.done.emit(None, str(e) or e.__class__.__name__)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        config.ensure_dirs()
        self.settings = config.load_settings()
        self.lib = Library(config.DB_FILE)
        self.thumbs = ThumbCache(self)
        self.job: Job | None = None
        self.regroup_wanted = False
        self.update_info: dict | None = None

        self.setWindowTitle(f"{config.APP_NAME} {config.APP_VERSION}")
        icon = config.RES_DIR / "icon.ico"
        if icon.is_file():
            self.setWindowIcon(QIcon(str(icon)))
        self.resize(1200, 800)

        # ---- toolbar
        tb = QToolBar("Main")
        tb.setMovable(False)
        tb.setIconSize(QSize(18, 18))
        tb.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.addToolBar(tb)
        st = self.style()
        self.act_add = QAction(st.standardIcon(QStyle.SP_DirOpenIcon), "Add photo folder", self)
        self.act_add.triggered.connect(self.add_folder)
        self.act_scan = QAction(st.standardIcon(QStyle.SP_BrowserReload), "Scan for new photos", self)
        self.act_scan.setShortcut(QKeySequence("F5"))
        self.act_scan.triggered.connect(self.start_scan)
        self.act_drive = QAction(st.standardIcon(QStyle.SP_DriveHDIcon), "Scan a whole drive", self)
        self.act_drive.triggered.connect(self.add_drive)
        tb.addAction(self.act_add)
        tb.addAction(self.act_drive)
        tb.addAction(self.act_scan)
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        tb.addWidget(spacer)
        self.btn_update = QPushButton("Check for updates")
        self.btn_update.setToolTip(f"You have GH Faces {config.APP_VERSION}. "
                                   "Updates come from the GH Faces page on GitHub.")
        self.btn_update.clicked.connect(self._update_button)
        self.act_update = tb.addWidget(self.btn_update)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find a person…")
        self.search.setClearButtonEnabled(True)
        self.search.setFixedWidth(240)
        self.search.textChanged.connect(self._search)
        tb.addWidget(self.search)

        # ---- menu
        m = self.menuBar().addMenu("&File")
        m.addAction(self.act_add)
        m.addAction(self.act_drive)
        m.addAction(self.act_scan)
        self.act_auto_scan = QAction("Scan for new photos automatically", self, checkable=True)
        self.act_auto_scan.setToolTip("When GH Faces opens and every hour while it's open")
        self.act_auto_scan.setChecked(bool(self.settings.get("auto_scan", True)))
        self.act_auto_scan.toggled.connect(self._toggle_auto_scan)
        m.addAction(self.act_auto_scan)
        m.addSeparator()
        m.addAction("Open the GH Faces data folder", lambda: open_file(str(config.DATA_DIR)))
        m.addSeparator()
        m.addAction("Exit", self.close)
        h = self.menuBar().addMenu("&Help")
        self.act_auto_update = QAction("Check for updates when GH Faces starts", self, checkable=True)
        self.act_auto_update.setChecked(bool(self.settings.get("check_updates", True)))
        self.act_auto_update.toggled.connect(self._toggle_updates)
        h.addAction("Check for updates", lambda: self.check_updates(manual=True))
        h.addAction(self.act_auto_update)
        h.addSeparator()
        h.addAction("About GH Faces and your privacy", self.about)

        # ---- body
        body = QWidget()
        lay = QHBoxLayout(body)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.nav = QListWidget()
        self.nav.setFixedWidth(200)
        self.nav.setIconSize(QSize(20, 20))
        self.nav.setStyleSheet("QListWidget { border: none; padding-top: 8px; font-size: 14px; }"
                               "QListWidget::item { padding: 9px 8px; }")
        for text, icon_kind in (("People", QStyle.SP_DirHomeIcon), ("Unnamed faces", QStyle.SP_FileDialogContentsView),
                                ("Hidden faces", QStyle.SP_DialogDiscardButton),
                                ("Photo folders", QStyle.SP_DirIcon)):
            self.nav.addItem(QListWidgetItem(st.standardIcon(icon_kind), text))
        self.nav.currentRowChanged.connect(self._nav)
        lay.addWidget(self.nav)
        right = QWidget()
        rlay = QVBoxLayout(right)
        rlay.setContentsMargins(0, 0, 0, 0)
        rlay.setSpacing(0)
        self.banner = QWidget()
        self.banner.setObjectName("banner")
        self.banner.setStyleSheet("#banner { background: #e3f4ec; border-bottom: 1px solid #b7dfcb; }"
                                  "#banner QLabel { color: #14563f; font-size: 13px; }")
        blay = QHBoxLayout(self.banner)
        blay.setContentsMargins(14, 8, 8, 8)
        self.banner_text = QLabel("")
        self.banner_text.setWordWrap(True)
        blay.addWidget(self.banner_text, 1)
        b_close = QPushButton("✕")
        b_close.setFlat(True)
        b_close.setFixedWidth(28)
        b_close.setToolTip("Hide this message")
        b_close.clicked.connect(lambda: self.banner.setVisible(False))
        blay.addWidget(b_close)
        self.banner.setVisible(False)
        rlay.addWidget(self.banner)
        self.stack = QStackedWidget()
        rlay.addWidget(self.stack, 1)
        lay.addWidget(right, 1)
        self.setCentralWidget(body)

        self.welcome = WelcomePage()
        self.welcome.add_folder.connect(self.add_folder)
        self.welcome.add_drive.connect(self.add_drive)
        self.people = PeoplePage(self)
        self.person = PersonPage(self)
        self.unnamed = UnnamedPage(self)
        self.hidden = HiddenPage(self)
        self.folders = FoldersPage(self)
        for w in (self.people, self.unnamed, self.hidden, self.folders, self.person, self.welcome):
            self.stack.addWidget(w)

        # ---- status bar
        sb = self.statusBar()
        self.status_label = QLabel("")
        sb.addWidget(self.status_label, 1)
        self.progress = QProgressBar()
        self.progress.setFixedWidth(260)
        self.progress.setVisible(False)
        sb.addPermanentWidget(self.progress)
        self.btn_stop = QPushButton("Stop")
        self.btn_stop.setVisible(False)
        self.btn_stop.clicked.connect(self.stop_job)
        sb.addPermanentWidget(self.btn_stop)

        self.regroup_timer = QTimer(self, singleShot=True, interval=400)
        self.regroup_timer.timeout.connect(self._run_regroup)

        geo = self.settings.get("window")
        if geo:
            try:
                self.restoreGeometry(bytes.fromhex(geo))
            except Exception:
                pass

        if not self.lib.folders():
            self.stack.setCurrentWidget(self.welcome)
            self.nav.setEnabled(False)
        else:
            self.nav.setCurrentRow(0 if self.lib.counts()["people"] else 1)
            self.status(self._summary())
        # look for new photos when GH Faces opens, and every hour while it stays open
        self.scan_timer = QTimer(self)
        self.scan_timer.setInterval(config.AUTO_SCAN_EVERY_MIN * 60 * 1000)
        self.scan_timer.timeout.connect(self._auto_scan)
        self.scan_timer.start()
        QTimer.singleShot(1500, self._auto_scan)

        # look for a new version when GH Faces opens, and every few hours while it stays open
        self._uc: UpdateCheck | None = None
        self.update_timer = QTimer(self)
        self.update_timer.setInterval(6 * 60 * 60 * 1000)
        self.update_timer.timeout.connect(self._auto_check)
        self.update_timer.start()
        QTimer.singleShot(3000, self._auto_check)

    # ------------------------------------------------------------ navigation
    def _nav(self, row: int) -> None:
        page = [self.people, self.unnamed, self.hidden, self.folders][row] if row >= 0 else self.people
        self.stack.setCurrentWidget(page)
        page.refresh()

    def show_people(self) -> None:
        self.nav.setCurrentRow(0)
        self._nav(0)

    def open_person(self, pid: int) -> None:
        self.nav.blockSignals(True)
        self.nav.setCurrentRow(0)
        self.nav.blockSignals(False)
        self.person.show_person(pid)
        self.stack.setCurrentWidget(self.person)

    def _search(self, text: str) -> None:
        self.people.search = text
        if self.stack.currentWidget() is not self.people:
            self.show_people()
        else:
            self.people.refresh()

    def refresh_current(self) -> None:
        w = self.stack.currentWidget()
        if hasattr(w, "refresh"):
            w.refresh()
        n = self.lib.counts()["unknown"]
        self.nav.item(1).setText(f"Unnamed faces ({n:,})" if n else "Unnamed faces")

    def changed(self, regroup: bool = False) -> None:
        """Something was named, fixed or removed: update the screen, and
        re-match faces in the background if needed."""
        self.refresh_current()
        if regroup:
            self.regroup_wanted = True
            self.regroup_timer.start()

    def status(self, text: str) -> None:
        self.status_label.setText(text)

    def _summary(self) -> str:
        c = self.lib.counts()
        return (f"{c['photos']:,} photos · {c['faces']:,} faces · {c['people']:,} people named · "
                f"{c['unknown']:,} faces without a name")

    # ------------------------------------------------------------ folders and scanning
    def add_folder(self) -> None:
        start = self.lib.folders()[0]["path"] if self.lib.folders() else str(Path.home() / "Pictures")
        path = QFileDialog.getExistingDirectory(self, "Choose a folder with photos", start)
        if path:
            self._add_path(path, "Add folder")

    def add_drive(self) -> None:
        dlg = DrivePicker(self)
        if dlg.exec() != DrivePicker.Accepted or not dlg.chosen():
            return
        self._add_path(dlg.chosen(), "Scan a whole drive")

    def _add_path(self, path: str, title: str) -> None:
        fid, msg = self.lib.add_folder(path)
        if fid is None:
            QMessageBox.information(self, title, msg)
            return
        self.nav.setEnabled(True)
        if self.stack.currentWidget() is self.welcome:
            self.nav.setCurrentRow(1)
        self.refresh_current()
        self.start_scan()

    def start_scan(self) -> None:
        if not self.lib.folders():
            self.add_folder()
            return
        if not engine.models_ready():
            QMessageBox.critical(self, "GH Faces", "The face models are missing from the GH Faces folder. "
                                 "Please reinstall GH Faces.")
            return
        if self.job and self.job.isRunning():
            if self.job.kind == "scan":
                return
            self.job.wait()
        self._start_job("scan")

    def _run_regroup(self) -> None:
        if not self.regroup_wanted:
            return
        if self.job and self.job.isRunning():
            return      # runs when the current job ends
        self.regroup_wanted = False
        self._start_job("regroup")

    def _start_job(self, kind: str) -> None:
        self.job = Job(kind, self)
        self.job.progress.connect(self._job_progress)
        self.job.finished_ok.connect(self._job_done)
        self.job.failed.connect(self._job_failed)
        self.act_scan.setEnabled(False)
        if kind == "scan":
            self.progress.setVisible(True)
            self.progress.setRange(0, 0)
            self.btn_stop.setVisible(True)
            self.status("Looking for new photos…")
        self.job.start()

    def _job_progress(self, msg: str, done: int, total: int) -> None:
        self.status(msg)
        if self.job and self.job.kind == "scan":
            if total:
                self.progress.setRange(0, total)
                self.progress.setValue(done)
            else:
                self.progress.setRange(0, 0)
            # show new faces as they arrive, without jumping around too often
            if done and done % 200 == 0 and self.stack.currentWidget() is self.folders:
                self.folders.refresh()

    def _show_added(self, added: list[tuple[str, int]], after_scan: bool) -> None:
        if not added:
            return
        def one(name, n):
            return f"{name} ({n:,} photo{'s' if n != 1 else ''})"
        names = ", ".join(one(n, c) for n, c in added[:6])
        if len(added) > 6:
            names += f" and {len(added) - 6} more people"
        lead = "New photos added to albums" if after_scan else "Found more photos of the people you named"
        self.banner_text.setText(f"<b>{lead}:</b> {names}. Your photo files stayed where they are.")
        self.banner.setVisible(True)

    def _job_done(self, kind: str, res: dict) -> None:
        self._job_ui_off()
        self._show_added(res.get("added_to") or [], kind == "scan")
        if kind == "scan":
            if res.get("stopped"):
                self.status("Scan stopped. Press “Scan for new photos” to carry on where it stopped.")
            else:
                def n(k, one, many):
                    v = int(res.get(k, 0) or 0)
                    return f"{v:,} {one if v == 1 else many}"
                parts = [f"Scan finished: {n('scanned', 'photo', 'photos')} checked, {n('faces', 'face', 'faces')} found"]
                added = sum(c for _n, c in res.get("added_to") or [])
                if added:
                    parts.append(f"{added:,} photo{'s' if added != 1 else ''} added to albums")
                if res.get("errors"):
                    parts.append(f"{n('errors', 'file', 'files')} couldn't be opened")
                self.status(". ".join(parts) + ".")
                if res.get("missing_folders") and not getattr(self.job, "auto", False):
                    QMessageBox.information(self, "Folder not found",
                                            "These folders couldn't be found, so they were skipped. If one is on a "
                                            "USB drive, plug it in and scan again:\n\n" + "\n".join(res["missing_folders"]))
        else:
            self.status(self._summary())
        self.refresh_current()
        if self.regroup_wanted:
            self.regroup_timer.start()

    def _job_failed(self, kind: str, err: str) -> None:
        self._job_ui_off()
        _log(err)
        QMessageBox.warning(self, "GH Faces", "Something went wrong while "
                            f"{'scanning' if kind == 'scan' else 'updating the groups'}:\n\n{err.splitlines()[0]}\n\n"
                            f"Details were saved in {config.LOG_FILE}")
        self.refresh_current()

    def _job_ui_off(self) -> None:
        self.progress.setVisible(False)
        self.btn_stop.setVisible(False)
        self.btn_stop.setEnabled(True)
        self.act_scan.setEnabled(True)

    def stop_job(self) -> None:
        if self.job and self.job.isRunning():
            self.job.stop.set()
            self.btn_stop.setEnabled(False)
            self.status("Stopping after the photos being read right now…")

    # ------------------------------------------------------------ people actions
    def _names(self, exclude: int | None = None) -> list[str]:
        return [r["name"] for r in self.lib.people() if r["id"] != exclude]

    def rename_person(self, pid: int | None) -> None:
        if pid is None:
            return
        p = self.lib.person(pid)
        if not p:
            return
        new = ask_person(self, "Rename", f"New name for {p['name']}:", [p["name"]], p["name"])
        if not new or new == p["name"]:
            return
        other = self.lib.person_by_name(new)
        if other and other["id"] != pid:
            if not confirm(self, "Rename", f"“{other['name']}” already exists. Put {p['name']}'s photos "
                           f"together with {other['name']}'s?", "Put together"):
                return
        keep = self.lib.rename_person(pid, new)
        self.changed(regroup=bool(other))
        if self.stack.currentWidget() is self.person:
            self.open_person(keep)

    def merge_person(self, pid: int | None) -> None:
        if pid is None:
            return
        p = self.lib.person(pid)
        names = self._names(exclude=pid)
        if not names:
            QMessageBox.information(self, "Merge", "There's nobody else to merge with yet.")
            return
        target = ask_person(self, "Merge", f"{p['name']} is the same person as:", names)
        if not target:
            return
        other = self.lib.person_by_name(target)
        if other is None:
            keep = self.lib.rename_person(pid, target)
        else:
            self.lib.merge_people(pid, other["id"])
            keep = other["id"]
        self.changed(regroup=True)
        if self.stack.currentWidget() is self.person:
            self.open_person(keep)

    def delete_person(self, pid: int | None) -> None:
        if pid is None:
            return
        p = self.lib.person(pid)
        if p and confirm(self, "Remove name", f"Remove the name “{p['name']}”?\n\nTheir faces go back to "
                         "Unnamed faces. Your photos are not touched.", "Remove name"):
            self.lib.delete_person(pid)
            self.show_people()
            self.changed(regroup=True)

    def move_faces(self, face_ids: list[int], exclude: int | None = None) -> None:
        name = ask_person(self, "Move faces", "Whose face is this?", self._names(exclude=exclude))
        if not name:
            return
        if exclude is not None:
            self.lib.reject_faces(face_ids, exclude)
        pid = self.lib.create_person(name)
        self.lib.assign_faces(face_ids, pid)
        self.changed(regroup=True)

    # ------------------------------------------------------------ updates and about
    def _toggle_updates(self, on: bool) -> None:
        self.settings["check_updates"] = on
        config.save_settings(self.settings)

    def _toggle_auto_scan(self, on: bool) -> None:
        self.settings["auto_scan"] = on
        config.save_settings(self.settings)

    def _auto_scan(self) -> None:
        """A quiet scan: only when it's switched on, there are folders, and nothing else is running."""
        if not self.settings.get("auto_scan", True) or not self.lib.folders() or not engine.models_ready():
            return
        if self.job and self.job.isRunning():
            return
        self._start_job("scan")
        self.job.auto = True

    def _auto_check(self) -> None:
        if self.settings.get("check_updates", True):
            self.check_updates(manual=False)

    def _update_button(self) -> None:
        if self.update_info:
            self.install_update()
        else:
            self.check_updates(manual=True)

    def check_updates(self, manual: bool = False) -> None:
        """Ask GitHub for a newer version without freezing the window."""
        if self._uc is not None and self._uc.isRunning():
            return
        if manual:
            self.btn_update.setEnabled(False)
            self.btn_update.setText("Checking for updates…")
        self._uc = UpdateCheck(self)
        self._uc.done.connect(lambda info, err: self._update_checked(info, err, manual))
        self._uc.start()

    def _update_checked(self, info: dict | None, err: str, manual: bool) -> None:
        self.btn_update.setEnabled(True)
        if info:
            self._update_found(info)
            if manual or self.settings.get("skipped_version") != info["version"]:
                self.install_update(asked_by_user=manual)
            return
        self.btn_update.setText("Check for updates")
        if not manual:
            return
        if err:
            QMessageBox.information(self, "Updates", "GH Faces couldn't reach GitHub to check for updates. "
                                    f"Please check your internet connection and try again.\n\n({err})")
        else:
            QMessageBox.information(self, "Updates", f"You have the latest version, GH Faces {config.APP_VERSION}.")

    def _update_found(self, info: dict) -> None:
        self.update_info = info
        self.btn_update.setText(f"⬆ Update to {info['version']}")
        self.btn_update.setToolTip(f"GH Faces {info['version']} is ready to install. You have {config.APP_VERSION}.")
        self.btn_update.setStyleSheet("QPushButton { font-weight: bold; color: white; background: #1f7a5a; "
                                      "border-radius: 4px; padding: 4px 12px; }")
        self.status(f"GH Faces {info['version']} is available. Click “Update to {info['version']}” to install it.")

    def install_update(self, asked_by_user: bool = True) -> None:
        info = self.update_info
        if not info:
            return
        box = QMessageBox(self)
        box.setWindowTitle("Update GH Faces")
        box.setIcon(QMessageBox.Information)
        box.setText(f"<b>GH Faces {info['version']} is available.</b> You have {config.APP_VERSION}.")
        notes = updater.clean_notes(info.get("notes") or "")
        box.setInformativeText((f"{notes}\n\n" if notes else "") +
                               "GH Faces will close, install the update and open again. "
                               "Your names, albums and photos are kept.")
        b_now = box.addButton("Update now", QMessageBox.AcceptRole)
        box.addButton("Later", QMessageBox.RejectRole)
        b_skip = None if asked_by_user else box.addButton("Skip this version", QMessageBox.DestructiveRole)
        box.setDefaultButton(b_now)
        box.exec()
        if b_skip is not None and box.clickedButton() is b_skip:
            self.settings["skipped_version"] = info["version"]
            config.save_settings(self.settings)
            return
        if box.clickedButton() is not b_now:
            return
        if self.job and self.job.isRunning():
            self.job.stop.set()
            self.job.wait(15000)
        dlg = QProgressDialog("Downloading the update…", "Cancel", 0, 100, self)
        dlg.setWindowModality(Qt.WindowModal)
        dlg.setMinimumDuration(0)
        cancelled = {"v": False}

        def prog(done, total):
            if total:
                dlg.setValue(int(done * 100 / total))
            from PySide6.QtWidgets import QApplication
            QApplication.processEvents()
            if dlg.wasCanceled():
                cancelled["v"] = True
                raise KeyboardInterrupt()
        try:
            setup = updater.download(info, prog)
            dlg.close()
            updater.run_installer(setup)
        except KeyboardInterrupt:
            return
        except Exception as e:
            dlg.close()
            QMessageBox.warning(self, "Update", f"The update couldn't be installed:\n\n{e}")
            return
        self.close()

    def about(self) -> None:
        QMessageBox.about(self, "About GH Faces",
                          f"<b>GH Faces {config.APP_VERSION}</b><br><br>"
                          "Finds the people in your photos and keeps an album for each person.<br><br>"
                          "<b>Your privacy:</b> the face finding runs on this computer. Your photos, the faces "
                          "and the names stay here and are never uploaded. Your photo files are never moved, "
                          "copied or changed.<br><br>"
                          f"GH Faces keeps what it learns in:<br>{config.DATA_DIR}<br><br>"
                          "The only internet use is checking GitHub for a newer version, which you can switch "
                          "off in the Help menu.<br><br>"
                          "Face models: YuNet (MIT) and SFace (Apache 2.0) from the OpenCV project.")

    def closeEvent(self, e) -> None:
        if self.job and self.job.isRunning():
            self.job.stop.set()
            self.job.wait(20000)
        if self._uc is not None and self._uc.isRunning():
            self._uc.wait(12000)
        self.settings["window"] = bytes(self.saveGeometry()).hex()
        config.save_settings(self.settings)
        self.lib.close()
        super().closeEvent(e)


def _log(text: str) -> None:
    try:
        config.ensure_dirs()
        with open(config.LOG_FILE, "a", encoding="utf-8") as f:
            import datetime
            f.write(f"\n---- {datetime.datetime.now():%Y-%m-%d %H:%M:%S}\n{text}\n")
    except Exception:
        pass

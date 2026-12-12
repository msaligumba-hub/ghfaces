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
                               QPushButton, QSizePolicy, QStackedWidget, QStyle, QToolBar, QWidget)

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
        try:
            report = lambda msg, done, total: self.progress.emit(msg, done, total)  # noqa: E731
            if self.kind == "scan":
                res = scanner.full_scan(lib, engine.FaceEngine, self.stop, report)
            else:
                res = scanner.regroup(lib, report)
            self.finished_ok.emit(self.kind, res)
        except scanner.Stopped:
            try:
                scanner.regroup(lib)
            except Exception:
                pass
            self.finished_ok.emit(self.kind, {"stopped": True})
        except Exception as e:
            self.failed.emit(self.kind, f"{e}\n\n{traceback.format_exc()}")
        finally:
            lib.close()


class UpdateCheck(QThread):
    found = Signal(dict)

    def run(self):
        try:
            info = updater.check()
            if info:
                self.found.emit(info)
        except Exception:
            pass   # offline, or no release yet: say nothing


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
        self.btn_update = QPushButton("")
        self.btn_update.setVisible(False)
        self.btn_update.clicked.connect(self.install_update)
        self.act_update = tb.addWidget(self.btn_update)
        self.act_update.setVisible(False)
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
        m.addSeparator()
        m.addAction("Open the GH Faces data folder", lambda: open_file(str(config.DATA_DIR)))
        m.addSeparator()
        m.addAction("Exit", self.close)
        h = self.menuBar().addMenu("&Help")
        self.act_auto_update = QAction("Check for updates when GH Faces starts", self, checkable=True)
        self.act_auto_update.setChecked(bool(self.settings.get("check_updates", True)))
        self.act_auto_update.toggled.connect(self._toggle_updates)
        h.addAction("Check for updates now", lambda: self.check_updates(manual=True))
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
        self.stack = QStackedWidget()
        lay.addWidget(self.stack, 1)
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
        if self.settings.get("check_updates", True):
            QTimer.singleShot(3000, self.check_updates)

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

    def _job_done(self, kind: str, res: dict) -> None:
        self._job_ui_off()
        if kind == "scan":
            if res.get("stopped"):
                self.status("Scan stopped. Press “Scan for new photos” to carry on where it stopped.")
            else:
                parts = [f"Scan finished: {res.get('scanned', 0):,} photos checked, {res.get('faces', 0):,} faces found"]
                if res.get("auto"):
                    parts.append(f"{res['auto']:,} faces matched to people you named")
                if res.get("errors"):
                    parts.append(f"{res['errors']:,} files couldn't be opened")
                self.status(". ".join(parts) + ".")
                if res.get("missing_folders"):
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

    def check_updates(self, manual: bool = False) -> None:
        if manual:
            try:
                info = updater.check()
            except Exception as e:
                QMessageBox.information(self, "Updates", f"Couldn't check for updates right now.\n\n{e}")
                return
            if not info:
                QMessageBox.information(self, "Updates", f"You have the latest version ({config.APP_VERSION}).")
                return
            self._update_found(info)
            return
        self._uc = UpdateCheck(self)
        self._uc.found.connect(self._update_found)
        self._uc.start()

    def _update_found(self, info: dict) -> None:
        self.update_info = info
        self.btn_update.setText(f"⬆ Update to {info['version']}")
        self.btn_update.setVisible(True)
        self.act_update.setVisible(True)

    def install_update(self) -> None:
        info = self.update_info
        if not info:
            return
        notes = (info.get("notes") or "").strip()
        if not confirm(self, "Update GH Faces", f"Install GH Faces {info['version']} now?\n\n{notes[:800]}\n\n"
                       "GH Faces will close, update and open again. Your names and faces are kept.", "Update"):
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

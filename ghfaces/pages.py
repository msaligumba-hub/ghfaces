"""The screens of GH Faces: People, one person's album, Unnamed faces,
Hidden faces, Folders and the welcome screen."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (QComboBox, QCompleter, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMenu, QMessageBox, QPushButton,
                               QSplitter, QStackedWidget, QTabWidget, QVBoxLayout, QWidget)

from .db import clean_name
from .ui_common import (FaceModel, PeopleModel, PhotoModel, all_values, confirm,
                        copy_text, make_grid, open_file, pixmap_from_jpeg, selected_values,
                        show_in_folder)


def _title(text: str) -> QLabel:
    lab = QLabel(text)
    f = lab.font()
    f.setPointSize(f.pointSize() + 8)
    f.setBold(True)
    lab.setFont(f)
    return lab


def _hint(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setWordWrap(True)
    lab.setStyleSheet("color: palette(placeholder-text);")
    return lab


def _empty(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setAlignment(Qt.AlignCenter)
    lab.setWordWrap(True)
    lab.setStyleSheet("color: palette(placeholder-text); font-size: 15px; padding: 40px;")
    return lab


class _Stack(QStackedWidget):
    """Shows a grid, or a friendly message when the grid is empty."""

    def __init__(self, grid: QWidget, empty_text: str):
        super().__init__()
        self.grid = grid
        self.msg = _empty(empty_text)
        self.addWidget(grid)
        self.addWidget(self.msg)

    def show_empty(self, empty: bool, text: str | None = None) -> None:
        if text:
            self.msg.setText(text)
        self.setCurrentIndex(1 if empty else 0)


# ====================================================================== welcome
class WelcomePage(QWidget):
    add_folder = Signal()
    add_drive = Signal()

    def __init__(self):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.addStretch(1)
        t = _title("Welcome to GH Faces")
        t.setAlignment(Qt.AlignCenter)
        lay.addWidget(t)
        txt = QLabel(
            "GH Faces finds the people in your photos and keeps an album for each person.\n\n"
            "1.  Choose the folder where your photos are (subfolders are included), or a whole drive.\n"
            "2.  GH Faces looks for faces and groups the ones that look alike.\n"
            "3.  Give each group a name once. New photos of that person are added by themselves.\n\n"
            "Your photos stay exactly where they are. Nothing is moved, copied or uploaded:\n"
            "the face finding runs on this computer only.")
        txt.setAlignment(Qt.AlignCenter)
        txt.setWordWrap(True)
        lay.addWidget(txt)
        b = QPushButton("Choose a photo folder…")
        b.setMinimumHeight(44)
        b.setMinimumWidth(260)
        b.clicked.connect(self.add_folder)
        b2 = QPushButton("Scan a whole drive…")
        b2.setMinimumHeight(44)
        b2.setMinimumWidth(200)
        b2.clicked.connect(self.add_drive)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(b)
        row.addWidget(b2)
        row.addStretch(1)
        lay.addSpacing(12)
        lay.addLayout(row)
        lay.addStretch(2)


# ====================================================================== people
class PeoplePage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.search = ""
        lay = QVBoxLayout(self)
        lay.addWidget(_title("People"))
        self.count = _hint("")
        lay.addWidget(self.count)
        self.model = PeopleModel(self)
        self.view = make_grid("person")
        self.view.setModel(self.model)
        self.view.activated.connect(lambda i: win.open_person(i.data(Qt.UserRole)))
        self.view.customContextMenuRequested.connect(self._menu)
        self.stack = _Stack(self.view, "")
        lay.addWidget(self.stack, 1)

    def refresh(self) -> None:
        lib = self.win.lib
        rows = [dict(id=r["id"], name=r["name"], photos=r["photos"], suggestions=r["suggestions"],
                     crop=lib.cover_crop(r["id"])) for r in lib.people(self.search)]
        self.model.set_rows(rows)
        unknown = lib.counts()["unknown"]
        if rows:
            self.count.setText(f"{len(rows)} {'person' if len(rows) == 1 else 'people'}. "
                               "Double-click a person to see their photos.")
        elif self.search:
            self.count.setText("")
        else:
            self.count.setText("")
        if self.search and not rows:
            self.stack.show_empty(True, f"Nobody called “{self.search}” yet.")
        elif not rows:
            self.stack.show_empty(True, "No names yet.\n\nOpen “Unnamed faces” on the left and give each group "
                                  "a name." if unknown else "No names yet. Add a photo folder and scan it first.")
        else:
            self.stack.show_empty(False)

    def _menu(self, pos) -> None:
        idx = self.view.indexAt(pos)
        if not idx.isValid():
            return
        pid = idx.data(Qt.UserRole)
        m = QMenu(self)
        m.addAction("Open", lambda: self.win.open_person(pid))
        m.addAction("Rename…", lambda: self.win.rename_person(pid))
        m.addAction("Merge into another person…", lambda: self.win.merge_person(pid))
        m.addSeparator()
        m.addAction("Remove this name…", lambda: self.win.delete_person(pid))
        m.exec(self.view.viewport().mapToGlobal(pos))


# ====================================================================== one person
class PersonPage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.pid: int | None = None
        self.name = ""
        lay = QVBoxLayout(self)

        head = QHBoxLayout()
        back = QPushButton("‹ People")
        back.clicked.connect(win.show_people)
        head.addWidget(back, 0, Qt.AlignTop)
        self.cover = QLabel()
        self.cover.setFixedSize(QSize(72, 72))
        head.addWidget(self.cover)
        col = QVBoxLayout()
        self.title = _title("")
        col.addWidget(self.title)
        self.sub = _hint("")
        col.addWidget(self.sub)
        head.addLayout(col, 1)
        for text, fn in (("Rename…", lambda: win.rename_person(self.pid)),
                         ("Merge into…", lambda: win.merge_person(self.pid)),
                         ("Remove name…", lambda: win.delete_person(self.pid))):
            b = QPushButton(text)
            b.clicked.connect(fn)
            head.addWidget(b, 0, Qt.AlignTop)
        lay.addLayout(head)

        self.tabs = QTabWidget()
        lay.addWidget(self.tabs, 1)

        # --- photos tab
        ph = QWidget()
        pl = QVBoxLayout(ph)
        pl.setContentsMargins(0, 6, 0, 0)
        row = QHBoxLayout()
        row.addWidget(QLabel("Show photos with:"))
        self.with_box = QComboBox()
        self.with_box.setMinimumWidth(200)
        self.with_box.currentIndexChanged.connect(self._load_photos)
        row.addWidget(self.with_box)
        row.addSpacing(16)
        row.addWidget(_hint("Double-click a photo to open it. Right-click for more."), 1)
        pl.addLayout(row)
        self.photo_model = PhotoModel(win.thumbs, self)
        self.photo_view = make_grid("photo")
        self.photo_view.setModel(self.photo_model)
        self.photo_view.activated.connect(lambda i: open_file(i.data(Qt.UserRole + 1)))
        self.photo_view.customContextMenuRequested.connect(self._photo_menu)
        self.photo_stack = _Stack(self.photo_view, "No photos.")
        pl.addWidget(self.photo_stack, 1)
        self.tabs.addTab(ph, "Photos")

        # --- faces tab
        fc = QWidget()
        fl = QVBoxLayout(fc)
        fl.setContentsMargins(0, 6, 0, 0)
        fl.addWidget(_hint("Every face in this album. Select the wrong ones (Ctrl+click for several) "
                           "to fix them."))
        bar = QHBoxLayout()
        self.b_not = QPushButton("Not this person")
        self.b_not.clicked.connect(self._not_person)
        self.b_move = QPushButton("Move to another person…")
        self.b_move.clicked.connect(self._move_faces)
        self.b_cover = QPushButton("Use as profile picture")
        self.b_cover.clicked.connect(self._use_cover)
        self.b_hide = QPushButton("Hide (stranger)")
        self.b_hide.clicked.connect(self._hide_faces)
        for b in (self.b_not, self.b_move, self.b_cover, self.b_hide):
            bar.addWidget(b)
        bar.addStretch(1)
        fl.addLayout(bar)
        self.face_model = FaceModel(self)
        self.face_view = make_grid("face")
        self.face_view.setModel(self.face_model)
        self.face_view.activated.connect(lambda i: open_file(i.data(Qt.UserRole + 1)))
        self.face_view.customContextMenuRequested.connect(lambda pos: self._face_menu(self.face_view, pos))
        fl.addWidget(self.face_view, 1)
        self.tabs.addTab(fc, "Faces")

        # --- suggestions tab
        sg = QWidget()
        sl = QVBoxLayout(sg)
        sl.setContentsMargins(0, 6, 0, 0)
        self.sugg_hint = _hint("")
        sl.addWidget(self.sugg_hint)
        bar2 = QHBoxLayout()
        self.b_yes = QPushButton("Yes, it's them")
        self.b_yes.clicked.connect(lambda: self._answer(True))
        self.b_no = QPushButton("No, it's not")
        self.b_no.clicked.connect(lambda: self._answer(False))
        b_all = QPushButton("Select all")
        b_all.clicked.connect(lambda: self.sugg_view.selectAll())
        for b in (self.b_yes, self.b_no, b_all):
            bar2.addWidget(b)
        bar2.addStretch(1)
        sl.addLayout(bar2)
        self.sugg_model = FaceModel(self)
        self.sugg_view = make_grid("face")
        self.sugg_view.setModel(self.sugg_model)
        self.sugg_view.activated.connect(lambda i: open_file(i.data(Qt.UserRole + 1)))
        self.sugg_view.customContextMenuRequested.connect(lambda pos: self._face_menu(self.sugg_view, pos))
        self.sugg_stack = _Stack(self.sugg_view, "Nothing to check right now.")
        sl.addWidget(self.sugg_stack, 1)
        self.tabs.addTab(sg, "Is this them?")

        for v in (self.face_view, self.sugg_view):
            v.selectionModel().selectionChanged.connect(self._update_buttons)
        self._update_buttons()

    # ---------------------------------------------------------- loading
    def show_person(self, pid: int) -> None:
        if pid != self.pid:
            self.tabs.setCurrentIndex(0)
        self.pid = pid
        self.refresh()

    def refresh(self) -> None:
        lib = self.win.lib
        if self.pid is None or lib.person(self.pid) is None:
            self.win.show_people()
            return
        p = lib.person(self.pid)
        self.name = p["name"]
        self.title.setText(self.name)
        self.cover.setPixmap(pixmap_from_jpeg(lib.cover_crop(self.pid), 72, round_=True))
        # "show photos with" list
        keep = self.with_box.currentData()
        self.with_box.blockSignals(True)
        self.with_box.clear()
        self.with_box.addItem(f"{self.name} (all photos)", None)
        for r in lib.people():
            if r["id"] != self.pid:
                self.with_box.addItem(f"{self.name} and {r['name']}", r["id"])
        i = self.with_box.findData(keep)
        self.with_box.setCurrentIndex(i if i >= 0 else 0)
        self.with_box.blockSignals(False)
        self._load_photos()
        faces = lib.faces_of_person(self.pid)
        self.face_model.set_rows([(r["id"], r["crop"], r["path"], "" if r["state"] == "confirmed" else "auto")
                                  for r in faces])
        sugg = lib.suggestions_for(self.pid)
        self.sugg_model.set_rows([(r["id"], r["crop"], r["path"], "") for r in sugg])
        self.sugg_stack.show_empty(not sugg)
        self.sugg_hint.setText(f"These faces look a bit like {self.name}. Select the ones that are "
                               f"{self.name} and press Yes, or the ones that aren't and press No."
                               if sugg else "")
        self.tabs.setTabText(1, f"Faces ({len(faces):,})")
        self.tabs.setTabText(2, f"Is this {self.name}? ({len(sugg)})" if sugg else f"Is this {self.name}?")
        self.b_yes.setText(f"Yes, it's {self.name}")
        self.b_no.setText(f"No, it's not {self.name}")
        self.b_not.setText(f"Not {self.name}")
        self._update_buttons()

    def _load_photos(self) -> None:
        if self.pid is None:
            return
        other = self.with_box.currentData()
        ids = [self.pid] + ([other] if other else [])
        rows = self.win.lib.photos_of(ids)
        self.photo_model.set_rows([(r["id"], r["path"]) for r in rows])
        n = len(rows)
        if other:
            self.sub.setText(f"{n:,} photo{'s' if n != 1 else ''} together")
            self.photo_stack.show_empty(n == 0, "No photos of them together yet.")
        else:
            self.sub.setText(f"{n:,} photo{'s' if n != 1 else ''}")
            self.photo_stack.show_empty(n == 0, "No photos.")
        self.tabs.setTabText(0, f"Photos ({n:,})")

    def _update_buttons(self, *a) -> None:
        nf = len(self.face_view.selectionModel().selectedIndexes())
        for b in (self.b_not, self.b_move, self.b_hide):
            b.setEnabled(nf > 0)
        self.b_cover.setEnabled(nf == 1)
        ns = len(self.sugg_view.selectionModel().selectedIndexes())
        self.b_yes.setEnabled(ns > 0)
        self.b_no.setEnabled(ns > 0)

    # ---------------------------------------------------------- actions
    def _not_person(self) -> None:
        ids = selected_values(self.face_view)
        if ids:
            self.win.lib.reject_faces(ids, self.pid)
            self.win.changed(regroup=True)

    def _move_faces(self) -> None:
        ids = selected_values(self.face_view)
        if ids:
            self.win.move_faces(ids, exclude=self.pid)

    def _hide_faces(self) -> None:
        ids = selected_values(self.face_view)
        if ids:
            self.win.lib.hide_faces(ids)
            self.win.changed(regroup=True)

    def _use_cover(self) -> None:
        ids = selected_values(self.face_view)
        if len(ids) == 1:
            self.win.lib.set_cover(self.pid, ids[0])
            self.win.changed()

    def _answer(self, yes: bool) -> None:
        ids = selected_values(self.sugg_view)
        if not ids:
            return
        if yes:
            self.win.lib.assign_faces(ids, self.pid)
        else:
            self.win.lib.reject_faces(ids, self.pid)
        self.win.changed(regroup=True)

    def _photo_menu(self, pos) -> None:
        idx = self.photo_view.indexAt(pos)
        if not idx.isValid():
            return
        if not self.photo_view.selectionModel().isSelected(idx):
            self.photo_view.setCurrentIndex(idx)
        path = idx.data(Qt.UserRole + 1)
        photo_ids = selected_values(self.photo_view) or [idx.data(Qt.UserRole)]
        names = self.win.lib.people_in_photo(idx.data(Qt.UserRole))
        m = QMenu(self)
        m.addAction("Open", lambda: open_file(path))
        m.addAction("Show in folder", lambda: show_in_folder(path))
        m.addAction("Copy file location", lambda: copy_text(path))
        if names:
            a = QAction("In this photo: " + ", ".join(names), m)
            a.setEnabled(False)
            m.addAction(a)
        m.addSeparator()
        n = len(photo_ids)
        m.addAction(f"{self.name} is not in {'this photo' if n == 1 else f'these {n} photos'}",
                    lambda: self._not_in_photos(photo_ids))
        m.exec(self.photo_view.viewport().mapToGlobal(pos))

    def _not_in_photos(self, photo_ids: list[int]) -> None:
        faces = []
        for ph in photo_ids:
            faces += self.win.lib.faces_in_photo_for(ph, self.pid)
        if faces:
            self.win.lib.reject_faces(faces, self.pid)
            self.win.changed(regroup=True)

    def _face_menu(self, view, pos) -> None:
        idx = view.indexAt(pos)
        if not idx.isValid():
            return
        path = idx.data(Qt.UserRole + 1)
        m = QMenu(self)
        m.addAction("Open photo", lambda: open_file(path))
        m.addAction("Show in folder", lambda: show_in_folder(path))
        m.exec(view.viewport().mapToGlobal(pos))


# ====================================================================== unnamed
class UnnamedPage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.grp = None
        lay = QVBoxLayout(self)
        lay.addWidget(_title("Unnamed faces"))
        lay.addWidget(_hint(
            "Faces that look alike are grouped together. Give a group a name and GH Faces will "
            "put that person's other photos in their album too. If a group mixes people, select the faces "
            "that don't belong (Ctrl+click for several) and name or hide just those."))
        split = QSplitter()
        lay.addWidget(split, 1)

        self.groups = QListWidget()
        self.groups.setIconSize(QSize(56, 56))
        self.groups.setMinimumWidth(190)
        self.groups.setMaximumWidth(300)
        self.groups.currentItemChanged.connect(self._group_changed)
        split.addWidget(self.groups)

        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(6, 0, 0, 0)
        row = QHBoxLayout()
        row.addWidget(QLabel("Who is this?"))
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("Type a name, or pick someone you already named")
        self.name_edit.returnPressed.connect(self._save_name)
        row.addWidget(self.name_edit, 1)
        self.b_name = QPushButton("Save name")
        self.b_name.setDefault(True)
        self.b_name.clicked.connect(self._save_name)
        row.addWidget(self.b_name)
        self.b_hide = QPushButton("Hide (strangers)")
        self.b_hide.clicked.connect(self._hide)
        row.addWidget(self.b_hide)
        rl.addLayout(row)
        self.sel_hint = _hint("")
        rl.addWidget(self.sel_hint)
        self.model = FaceModel(self)
        self.view = make_grid("face")
        self.view.setModel(self.model)
        self.view.activated.connect(lambda i: open_file(i.data(Qt.UserRole + 1)))
        self.view.customContextMenuRequested.connect(self._menu)
        self.view.selectionModel().selectionChanged.connect(self._update_buttons)
        self.stack = _Stack(self.view, "")
        rl.addWidget(self.stack, 1)
        split.addWidget(right)
        split.setStretchFactor(1, 1)
        self.completer = QCompleter([])
        self.completer.setCaseSensitivity(Qt.CaseInsensitive)
        self.completer.setFilterMode(Qt.MatchContains)
        self.name_edit.setCompleter(self.completer)

    def refresh(self) -> None:
        lib = self.win.lib
        keep = self.grp if self.groups.count() else "first"
        self.completer.model().setStringList([r["name"] for r in lib.people()])
        self.groups.blockSignals(True)
        self.groups.clear()
        select_row = 0
        for i, (grp, n, sample) in enumerate(lib.unknown_groups()):
            faces = f"{n:,} face{'s' if n != 1 else ''}"
            text = faces if grp is not None else f"Seen only once\n{faces}"
            it = QListWidgetItem(text)
            it.setData(Qt.UserRole, grp)
            it.setIcon(pixmap_from_jpeg(lib.crop(sample), 56, round_=True))
            self.groups.addItem(it)
            if grp == keep:
                select_row = i
        self.groups.blockSignals(False)
        if self.groups.count():
            self.groups.setCurrentRow(min(select_row, self.groups.count() - 1))
            self._group_changed(self.groups.currentItem(), None)
            self.stack.show_empty(False)
        else:
            self.grp = None
            self.model.set_rows([])
            self.stack.show_empty(True, "All faces have a name. 🎉" if lib.counts()["faces"]
                                  else "No faces yet. Add a photo folder and scan it.")
        self._update_buttons()

    def _group_changed(self, cur, _prev) -> None:
        if cur is None:
            return
        self.grp = cur.data(Qt.UserRole)
        rows = self.win.lib.faces_in_group(self.grp)
        self.model.set_rows([(r["id"], r["crop"], r["path"], "") for r in rows])
        self.view.scrollToTop()
        self._update_buttons()

    def _targets(self) -> list[int]:
        sel = selected_values(self.view)
        if sel:
            return sel
        if self.grp is None:          # "seen once" faces are different people: never name them all at once
            return []
        return all_values(self.view)

    def _update_buttons(self, *a) -> None:
        sel = len(self.view.selectionModel().selectedIndexes())
        total = self.model.rowCount()
        if sel:
            self.b_name.setText(f"Name {sel} selected")
            self.b_hide.setText(f"Hide {sel} selected")
            self.sel_hint.setText("Only the selected faces will be named or hidden.")
        elif self.grp is None:
            self.b_name.setText("Save name")
            self.b_hide.setText("Hide (strangers)")
            self.sel_hint.setText("These faces were each seen once. Select the faces of one person, then name them."
                                  if total else "")
        else:
            self.b_name.setText(f"Name all {total}")
            self.b_hide.setText(f"Hide all {total}")
            self.sel_hint.setText("")
        has = bool(self._targets())
        self.b_name.setEnabled(has)
        self.b_hide.setEnabled(has)
        self.name_edit.setEnabled(total > 0)

    def _save_name(self) -> None:
        ids = self._targets()
        if not ids:
            return
        try:
            name = clean_name(self.name_edit.text())
        except ValueError as e:
            QMessageBox.information(self, "Name", str(e))
            return
        pid = self.win.lib.create_person(name)
        self.win.lib.assign_faces(ids, pid)
        self.name_edit.clear()
        self.win.status(f"Saved {len(ids)} face{'s' if len(ids) != 1 else ''} as {name}. "
                        "Looking for more photos of them…")
        self.win.changed(regroup=True)

    def _hide(self) -> None:
        ids = self._targets()
        if not ids:
            return
        if len(ids) > 1 and not selected_values(self.view):
            if not confirm(self, "Hide faces", f"Hide these {len(ids)} faces? They won't be grouped or "
                           "asked about again. You can bring them back from “Hidden faces”.", "Hide"):
                return
        self.win.lib.hide_faces(ids)
        self.win.changed(regroup=True)

    def _menu(self, pos) -> None:
        idx = self.view.indexAt(pos)
        if not idx.isValid():
            return
        path = idx.data(Qt.UserRole + 1)
        m = QMenu(self)
        m.addAction("Open photo", lambda: open_file(path))
        m.addAction("Show in folder", lambda: show_in_folder(path))
        m.exec(self.view.viewport().mapToGlobal(pos))


# ====================================================================== hidden
class HiddenPage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        lay = QVBoxLayout(self)
        lay.addWidget(_title("Hidden faces"))
        lay.addWidget(_hint("Faces you hid, such as strangers in the background. Select some and press "
                            "Bring back to see them in Unnamed faces again."))
        row = QHBoxLayout()
        self.b = QPushButton("Bring back")
        self.b.clicked.connect(self._unhide)
        row.addWidget(self.b)
        row.addStretch(1)
        lay.addLayout(row)
        self.model = FaceModel(self)
        self.view = make_grid("face")
        self.view.setModel(self.model)
        self.view.activated.connect(lambda i: open_file(i.data(Qt.UserRole + 1)))
        self.view.selectionModel().selectionChanged.connect(
            lambda *a: self.b.setEnabled(bool(self.view.selectionModel().selectedIndexes())))
        self.stack = _Stack(self.view, "No hidden faces.")
        lay.addWidget(self.stack, 1)
        self.b.setEnabled(False)

    def refresh(self) -> None:
        rows = self.win.lib.hidden_faces()
        self.model.set_rows([(r["id"], r["crop"], r["path"], "") for r in rows])
        self.stack.show_empty(not rows)
        self.b.setEnabled(False)

    def _unhide(self) -> None:
        ids = selected_values(self.view)
        if ids:
            self.win.lib.unhide_faces(ids)
            self.win.changed(regroup=True)


# ====================================================================== folders
class FoldersPage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        lay = QVBoxLayout(self)
        lay.addWidget(_title("Photo folders"))
        lay.addWidget(_hint("GH Faces looks for photos in these folders and all the folders inside them. "
                            "It never moves, copies or changes your photos. Removing a folder here only "
                            "removes it from GH Faces; the photos stay on your computer."))
        row = QHBoxLayout()
        b_add = QPushButton("Add a folder…")
        b_add.clicked.connect(win.add_folder)
        self.b_remove = QPushButton("Remove from GH Faces")
        self.b_remove.clicked.connect(self._remove)
        b_drive = QPushButton("Add a whole drive…")
        b_drive.clicked.connect(win.add_drive)
        b_scan = QPushButton("Scan for new photos")
        b_scan.clicked.connect(win.start_scan)
        for b in (b_add, b_drive, self.b_remove, b_scan):
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        self.list = QListWidget()
        self.list.itemSelectionChanged.connect(
            lambda: self.b_remove.setEnabled(bool(self.list.selectedItems())))
        lay.addWidget(self.list, 1)
        self.stats = _hint("")
        lay.addWidget(self.stats)
        self.b_remove.setEnabled(False)

    def refresh(self) -> None:
        self.list.clear()
        for f in self.win.lib.folders():
            it = QListWidgetItem(f"{f['path']}    —    {f['photos']:,} photos")
            it.setData(Qt.UserRole, f["id"])
            it.setData(Qt.UserRole + 1, f["path"])
            self.list.addItem(it)
        c = self.win.lib.counts()
        self.stats.setText(f"{c['photos']:,} photos · {c['scanned']:,} scanned · {c['faces']:,} faces found · "
                           f"{c['people']:,} people named")

    def _remove(self) -> None:
        items = self.list.selectedItems()
        if not items:
            return
        it = items[0]
        if confirm(self, "Remove folder",
                   f"Remove this folder from GH Faces?\n\n{it.data(Qt.UserRole + 1)}\n\n"
                   "The photos stay on your computer. GH Faces forgets the faces it found in them "
                   "(names you gave other photos are kept).", "Remove"):
            self.win.lib.remove_folder(it.data(Qt.UserRole))
            self.win.changed(regroup=True)


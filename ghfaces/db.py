"""The GH Faces library: a small SQLite database on this computer.

It stores where your photos are, the faces found in them (a small face
picture plus 128 numbers that describe the face), and the names you gave.
It never stores copies of your photos.
"""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path

import numpy as np

SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS folders (
    id INTEGER PRIMARY KEY,
    path TEXT NOT NULL UNIQUE,
    added_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS photos (
    id INTEGER PRIMARY KEY,
    folder_id INTEGER NOT NULL REFERENCES folders(id) ON DELETE CASCADE,
    path TEXT NOT NULL UNIQUE,
    size INTEGER NOT NULL,
    mtime REAL NOT NULL,
    taken TEXT,
    width INTEGER,
    height INTEGER,
    status INTEGER NOT NULL DEFAULT 0,      -- 0 waiting, 1 scanned, 2 could not read
    face_count INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS photos_folder ON photos(folder_id);
CREATE INDEX IF NOT EXISTS photos_status ON photos(status);
CREATE TABLE IF NOT EXISTS people (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    cover_face_id INTEGER,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS faces (
    id INTEGER PRIMARY KEY,
    photo_id INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
    x REAL, y REAL, w REAL, h REAL,
    score REAL,
    emb BLOB NOT NULL,
    crop BLOB,
    person_id INTEGER REFERENCES people(id) ON DELETE SET NULL,
    state TEXT NOT NULL DEFAULT 'unknown',  -- unknown, auto, confirmed, hidden
    sugg_person INTEGER REFERENCES people(id) ON DELETE SET NULL,
    sugg_score REAL,
    grp INTEGER
);
CREATE INDEX IF NOT EXISTS faces_photo ON faces(photo_id);
CREATE INDEX IF NOT EXISTS faces_person ON faces(person_id);
CREATE INDEX IF NOT EXISTS faces_state ON faces(state);
CREATE INDEX IF NOT EXISTS faces_grp ON faces(grp);
CREATE TABLE IF NOT EXISTS rejects (
    face_id INTEGER NOT NULL REFERENCES faces(id) ON DELETE CASCADE,
    person_id INTEGER NOT NULL REFERENCES people(id) ON DELETE CASCADE,
    PRIMARY KEY (face_id, person_id)
);
"""

EMB_DIM = 128


def emb_to_blob(v: np.ndarray) -> bytes:
    return np.asarray(v, dtype=np.float32).reshape(-1).tobytes()


def blob_to_emb(b: bytes) -> np.ndarray:
    return np.frombuffer(b, dtype=np.float32)


def _norm(p: str | Path) -> str:
    return str(Path(p).resolve())


class Library:
    """One connection to the library. Each thread opens its own."""

    def __init__(self, db_file: Path):
        db_file = Path(db_file)
        db_file.parent.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(str(db_file), timeout=30)
        self.con.row_factory = sqlite3.Row
        self.con.execute("PRAGMA journal_mode = WAL")
        self.con.execute("PRAGMA synchronous = NORMAL")
        self.con.execute("PRAGMA busy_timeout = 30000")
        self.con.executescript(SCHEMA)
        self.con.commit()

    def close(self) -> None:
        self.con.close()

    # ------------------------------------------------------------ folders
    def folders(self) -> list[sqlite3.Row]:
        return self.con.execute(
            "SELECT f.id, f.path, (SELECT COUNT(*) FROM photos p WHERE p.folder_id=f.id) AS photos "
            "FROM folders f ORDER BY f.path COLLATE NOCASE").fetchall()

    def add_folder(self, path: str | Path) -> tuple[int | None, str]:
        """Add a folder. Returns (id, message). A folder inside one that is
        already added is not added twice."""
        p = _norm(path)
        for row in self.folders():
            existing = row["path"]
            if _is_inside(p, existing):
                return None, f"It's already included, because it's inside {existing}."
        # a new parent folder takes over subfolders already added (their photos are kept)
        cur =self.con.execute("INSERT INTO folders(path, added_at) VALUES(?, ?)", (p, time.time()))
        new_id = cur.lastrowid
        for row in self.folders():
            if row["id"] != new_id and _is_inside(row["path"], p):
                self.con.execute("UPDATE photos SET folder_id=? WHERE folder_id=?", (new_id, row["id"]))
                self.con.execute("DELETE FROM folders WHERE id=?", (row["id"],))
        self.con.commit()
        return new_id, ""

    def remove_folder(self, folder_id: int) -> None:
        """Forget a folder and everything found in it. The photos on disk stay."""
        self.con.execute("DELETE FROM folders WHERE id=?", (folder_id,))
        self.con.commit()
        self.drop_empty_covers()

    # ------------------------------------------------------------ photos
    def photo_index(self, folder_id: int) -> dict[str, tuple[int, int, float, int]]:
        rows = self.con.execute(
            "SELECT id, path, size, mtime, status FROM photos WHERE folder_id=?", (folder_id,))
        return {r["path"]: (r["id"], r["size"], r["mtime"], r["status"]) for r in rows}

    def upsert_photo(self, folder_id: int, path: str, size: int, mtime: float) -> int:
        row = self.con.execute("SELECT id FROM photos WHERE path=?", (path,)).fetchone()
        if row:
            self.con.execute("DELETE FROM faces WHERE photo_id=?", (row["id"],))
            self.con.execute(
                "UPDATE photos SET folder_id=?, size=?, mtime=?, status=0, face_count=0 WHERE id=?",
                (folder_id, size, mtime, row["id"]))
            return row["id"]
        cur = self.con.execute(
            "INSERT INTO photos(folder_id, path, size, mtime) VALUES(?,?,?,?)",
            (folder_id, path, size, mtime))
        return cur.lastrowid

    def delete_photos(self, ids: list[int]) -> None:
        for chunk in _chunks(ids, 500):
            self.con.executemany("DELETE FROM photos WHERE id=?", [(i,) for i in chunk])

    def pending_photos(self) -> list[sqlite3.Row]:
        return self.con.execute("SELECT id, path FROM photos WHERE status=0 ORDER BY id").fetchall()

    def save_scan_result(self, photo_id: int, ok: bool, width: int, height: int,
                         taken: str | None, faces: list[dict]) -> None:
        self.con.execute("DELETE FROM faces WHERE photo_id=?", (photo_id,))
        for f in faces:
            self.con.execute(
                "INSERT INTO faces(photo_id, x, y, w, h, score, emb, crop) VALUES(?,?,?,?,?,?,?,?)",
                (photo_id, f["x"], f["y"], f["w"], f["h"], f["score"], emb_to_blob(f["emb"]), f["crop"]))
        self.con.execute(
            "UPDATE photos SET status=?, width=?, height=?, taken=?, face_count=? WHERE id=?",
            (1 if ok else 2, width, height, taken, len(faces), photo_id))

    def commit(self) -> None:
        self.con.commit()

    def counts(self) -> dict:
        c = self.con.execute
        return {
            "photos": c("SELECT COUNT(*) FROM photos").fetchone()[0],
            "scanned": c("SELECT COUNT(*) FROM photos WHERE status>0").fetchone()[0],
            "faces": c("SELECT COUNT(*) FROM faces").fetchone()[0],
            "people": c("SELECT COUNT(*) FROM people").fetchone()[0],
            "unknown": c("SELECT COUNT(*) FROM faces WHERE state='unknown'").fetchone()[0],
            "hidden": c("SELECT COUNT(*) FROM faces WHERE state='hidden'").fetchone()[0],
        }

    def album_photos(self) -> dict[int, set[int]]:
        """For each named person, the photos in their album."""
        out: dict[int, set[int]] = {}
        for pid, ph in self.con.execute(
                "SELECT DISTINCT person_id, photo_id FROM faces "
                "WHERE person_id IS NOT NULL AND state IN ('auto','confirmed')"):
            out.setdefault(pid, set()).add(ph)
        return out

    def added_to_albums(self, before: dict[int, set[int]]) -> list[tuple[str, int]]:
        """(name, number of photos) for albums that gained photos since `before`, most first."""
        after = self.album_photos()
        names = {r[0]: r[1] for r in self.con.execute("SELECT id, name FROM people")}
        gained = [(names[pid], len(ph - before.get(pid, set()))) for pid, ph in after.items() if pid in names]
        return sorted([g for g in gained if g[1] > 0], key=lambda g: (-g[1], g[0].lower()))

    # ------------------------------------------------------------ people
    def people(self, search: str = "") -> list[sqlite3.Row]:
        q = ("SELECT p.id, p.name, p.cover_face_id, "
             " (SELECT COUNT(DISTINCT f.photo_id) FROM faces f WHERE f.person_id=p.id "
             "   AND f.state IN ('auto','confirmed')) AS photos, "
             " (SELECT COUNT(*) FROM faces f WHERE f.sugg_person=p.id AND f.state='unknown') AS suggestions "
             "FROM people p ")
        args: tuple = ()
        if search.strip():
            q += "WHERE p.name LIKE ? "
            args = (f"%{search.strip()}%",)
        q += "ORDER BY photos DESC, p.name COLLATE NOCASE"
        return self.con.execute(q, args).fetchall()

    def person(self, person_id: int) -> sqlite3.Row | None:
        return self.con.execute("SELECT * FROM people WHERE id=?", (person_id,)).fetchone()

    def person_by_name(self, name: str) -> sqlite3.Row | None:
        return self.con.execute("SELECT * FROM people WHERE name=? COLLATE NOCASE",
                                (name.strip(),)).fetchone()

    def create_person(self, name: str) -> int:
        name = clean_name(name)
        row = self.person_by_name(name)
        if row:
            return row["id"]
        cur = self.con.execute("INSERT INTO people(name, created_at) VALUES(?, ?)", (name, time.time()))
        self.con.commit()
        return cur.lastrowid

    def rename_person(self, person_id: int, new_name: str) -> int:
        """Rename. If another person already has that name, the two are
        merged. Returns the id that remains."""
        new_name = clean_name(new_name)
        other = self.person_by_name(new_name)
        if other and other["id"] != person_id:
            self.merge_people(person_id, other["id"])
            return other["id"]
        self.con.execute("UPDATE people SET name=? WHERE id=?", (new_name, person_id))
        self.con.commit()
        return person_id

    def merge_people(self, from_id: int, into_id: int) -> None:
        if from_id == into_id:
            return
        c = self.con
        c.execute("UPDATE faces SET person_id=? WHERE person_id=?", (into_id, from_id))
        c.execute("UPDATE faces SET sugg_person=NULL, sugg_score=NULL WHERE sugg_person=?", (from_id,))
        c.execute("INSERT OR IGNORE INTO rejects(face_id, person_id) "
                  "SELECT face_id, ? FROM rejects WHERE person_id=?", (into_id, from_id))
        c.execute("DELETE FROM people WHERE id=?", (from_id,))
        c.commit()
        self.drop_empty_covers()

    def delete_person(self, person_id: int) -> None:
        """Remove a name. Its faces go back to the unnamed faces."""
        c = self.con
        c.execute("UPDATE faces SET state='unknown', person_id=NULL WHERE person_id=? "
                  "AND state IN ('auto','confirmed')", (person_id,))
        c.execute("UPDATE faces SET sugg_person=NULL, sugg_score=NULL WHERE sugg_person=?", (person_id,))
        c.execute("DELETE FROM people WHERE id=?", (person_id,))
        c.commit()

    def set_cover(self, person_id: int, face_id: int) -> None:
        self.con.execute("UPDATE people SET cover_face_id=? WHERE id=?", (face_id, person_id))
        self.con.commit()

    def drop_empty_covers(self) -> None:
        self.con.execute("UPDATE people SET cover_face_id=NULL WHERE cover_face_id IS NOT NULL AND "
                         "cover_face_id NOT IN (SELECT id FROM faces WHERE person_id=people.id)")
        self.con.commit()

    def cover_crop(self, person_id: int) -> bytes | None:
        row = self.con.execute(
            "SELECT f.crop FROM people p JOIN faces f ON f.id=p.cover_face_id AND f.person_id=p.id "
            "WHERE p.id=?", (person_id,)).fetchone()
        if row:
            return row[0]
        row = self.con.execute(
            "SELECT crop FROM faces WHERE person_id=? AND state IN ('confirmed','auto') "
            "ORDER BY (state='confirmed') DESC, score*w DESC LIMIT 1", (person_id,)).fetchone()
        return row[0] if row else None

    # ------------------------------------------------------------ faces
    def assign_faces(self, face_ids: list[int], person_id: int) -> None:
        """You said these faces are this person."""
        for chunk in _chunks(face_ids, 500):
            self.con.executemany(
                "UPDATE faces SET person_id=?, state='confirmed', sugg_person=NULL, sugg_score=NULL, grp=NULL "
                "WHERE id=?", [(person_id, i) for i in chunk])
            self.con.executemany("DELETE FROM rejects WHERE face_id=? AND person_id=?",
                                 [(i, person_id) for i in chunk])
        self.con.commit()

    def reject_faces(self, face_ids: list[int], person_id: int) -> None:
        """You said these faces are NOT this person."""
        for chunk in _chunks(face_ids, 500):
            self.con.executemany(
                "UPDATE faces SET person_id=NULL, state='unknown', sugg_person=NULL, sugg_score=NULL "
                "WHERE id=? AND (person_id=? OR sugg_person=?)", [(i, person_id, person_id) for i in chunk])
            self.con.executemany("INSERT OR IGNORE INTO rejects(face_id, person_id) VALUES(?,?)",
                                 [(i, person_id) for i in chunk])
        self.con.commit()
        self.drop_empty_covers()

    def hide_faces(self, face_ids: list[int]) -> None:
        for chunk in _chunks(face_ids, 500):
            self.con.executemany(
                "UPDATE faces SET state='hidden', person_id=NULL, sugg_person=NULL, sugg_score=NULL, grp=NULL "
                "WHERE id=?", [(i,) for i in chunk])
        self.con.commit()
        self.drop_empty_covers()

    def unhide_faces(self, face_ids: list[int]) -> None:
        for chunk in _chunks(face_ids, 500):
            self.con.executemany("UPDATE faces SET state='unknown' WHERE id=? AND state='hidden'",
                                 [(i,) for i in chunk])
        self.con.commit()

    def faces_of_person(self, person_id: int) -> list[sqlite3.Row]:
        return self.con.execute(
            "SELECT f.id, f.crop, f.state, f.photo_id, p.path FROM faces f JOIN photos p ON p.id=f.photo_id "
            "WHERE f.person_id=? AND f.state IN ('auto','confirmed') "
            "ORDER BY f.state='confirmed', COALESCE(p.taken, '') DESC, p.id DESC", (person_id,)).fetchall()

    def suggestions_for(self, person_id: int) -> list[sqlite3.Row]:
        return self.con.execute(
            "SELECT f.id, f.crop, f.photo_id, p.path, f.sugg_score FROM faces f "
            "JOIN photos p ON p.id=f.photo_id WHERE f.sugg_person=? AND f.state='unknown' "
            "ORDER BY f.sugg_score DESC", (person_id,)).fetchall()

    def photos_of(self, person_ids: list[int]) -> list[sqlite3.Row]:
        """Photos that show every one of these people, newest first."""
        if not person_ids:
            return []
        q = ("SELECT p.id, p.path, p.taken, p.mtime FROM photos p WHERE p.status=1 " +
             " ".join("AND EXISTS (SELECT 1 FROM faces f WHERE f.photo_id=p.id AND f.person_id=? "
                      "AND f.state IN ('auto','confirmed'))" for _ in person_ids) +
             " ORDER BY COALESCE(p.taken, datetime(p.mtime, 'unixepoch')) DESC, p.path")
        return self.con.execute(q, tuple(person_ids)).fetchall()

    def faces_in_photo_for(self, photo_id: int, person_id: int) -> list[int]:
        return [r[0] for r in self.con.execute(
            "SELECT id FROM faces WHERE photo_id=? AND person_id=? AND state IN ('auto','confirmed')",
            (photo_id, person_id))]

    def people_in_photo(self, photo_id: int) -> list[str]:
        return [r[0] for r in self.con.execute(
            "SELECT DISTINCT pe.name FROM faces f JOIN people pe ON pe.id=f.person_id "
            "WHERE f.photo_id=? AND f.state IN ('auto','confirmed') ORDER BY pe.name", (photo_id,))]

    def unknown_groups(self) -> list[tuple[int | None, int, int]]:
        """(group, face count, sample face id). Group None = faces seen only once."""
        rows = self.con.execute(
            "SELECT grp, COUNT(*) n, MAX(id) sample FROM faces WHERE state='unknown' AND grp IS NOT NULL "
            "GROUP BY grp ORDER BY n DESC").fetchall()
        out = [(r["grp"], r["n"], r["sample"]) for r in rows]
        single = self.con.execute(
            "SELECT COUNT(*), MAX(id) FROM faces WHERE state='unknown' AND grp IS NULL").fetchone()
        if single[0]:
            out.append((None, single[0], single[1]))
        return out

    def faces_in_group(self, grp: int | None) -> list[sqlite3.Row]:
        if grp is None:
            where, args = "f.grp IS NULL", ()
        else:
            where, args = "f.grp=?", (grp,)
        return self.con.execute(
            f"SELECT f.id, f.crop, f.photo_id, p.path FROM faces f JOIN photos p ON p.id=f.photo_id "
            f"WHERE f.state='unknown' AND {where} ORDER BY f.score*f.w DESC", args).fetchall()

    def hidden_faces(self) -> list[sqlite3.Row]:
        return self.con.execute(
            "SELECT f.id, f.crop, f.photo_id, p.path FROM faces f JOIN photos p ON p.id=f.photo_id "
            "WHERE f.state='hidden' ORDER BY f.id DESC").fetchall()

    def crop(self, face_id: int) -> bytes | None:
        row = self.con.execute("SELECT crop FROM faces WHERE id=?", (face_id,)).fetchone()
        return row[0] if row else None

    def photo_path_of_face(self, face_id: int) -> str | None:
        row = self.con.execute("SELECT p.path FROM faces f JOIN photos p ON p.id=f.photo_id WHERE f.id=?",
                               (face_id,)).fetchone()
        return row[0] if row else None

    # ---- bulk data for matching and grouping
    def embeddings(self, where: str, args: tuple = ()) -> tuple[np.ndarray, np.ndarray, list]:
        """(face ids, embedding matrix, person ids) for faces matching `where`."""
        rows = self.con.execute(f"SELECT id, emb, person_id FROM faces WHERE {where}", args).fetchall()
        ids = np.array([r[0] for r in rows], dtype=np.int64)
        if rows:
            mat = np.vstack([blob_to_emb(r[1]) for r in rows]).astype(np.float32)
        else:
            mat = np.zeros((0, EMB_DIM), dtype=np.float32)
        return ids, mat, [r[2] for r in rows]

    def rejects_map(self) -> dict[int, set[int]]:
        out: dict[int, set[int]] = {}
        for fid, pid in self.con.execute("SELECT face_id, person_id FROM rejects"):
            out.setdefault(fid, set()).add(pid)
        return out


def clean_name(name: str) -> str:
    name = " ".join(str(name).split())
    if not name:
        raise ValueError("Please type a name.")
    return name[:80]


def _is_inside(child: str, parent: str) -> bool:
    c = Path(child)
    p = Path(parent)
    try:
        c.relative_to(p)
        return True
    except ValueError:
        return False


def _chunks(seq, n):
    seq = list(seq)
    for i in range(0, len(seq), n):
        yield seq[i:i + n]

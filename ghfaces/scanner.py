"""Scanning photo folders and keeping the face groups up to date.

This module has no window code, so it can be tested on its own. The app
runs it on a background thread.
"""
from __future__ import annotations

import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable


from . import cluster, config
from .db import Library

Progress = Callable[[str, int, int], None]   # (message, done, total)
# Folders that hold Windows, programs and app files rather than people's photos.
# They matter most when a whole drive such as C: is scanned.
SKIP_DIR_NAMES = {"$recycle.bin", "system volume information", "appdata", "node_modules",
                  "windows", "windows.old", "program files", "program files (x86)", "programdata",
                  "perflogs", "recovery", "msocache", "config.msi", "boot", "site-packages",
                  "steamapps", "__pycache__"}


class Stopped(Exception):
    pass


def _walk_photos(root: str, stop: threading.Event):
    for dirpath, dirnames, filenames in os.walk(root):
        if stop.is_set():
            raise Stopped()
        dirnames[:] = [d for d in dirnames
                       if not d.startswith((".", "$")) and d.lower() not in SKIP_DIR_NAMES]
        for name in filenames:
            if name.startswith("."):
                continue
            if os.path.splitext(name)[1].lower() in config.PHOTO_EXTS:
                yield os.path.join(dirpath, name)


def find_new_photos(lib: Library, stop: threading.Event, progress: Progress) -> dict:
    """Look through the folders for new, changed and deleted photos."""
    added = changed = removed = 0
    missing_folders = []
    for folder in lib.folders():
        root = folder["path"]
        if not os.path.isdir(root):
            missing_folders.append(root)        # e.g. a USB drive that isn't plugged in
            continue
        known = lib.photo_index(folder["id"])
        seen = set()
        n = 0
        for path in _walk_photos(root, stop):
            path = str(Path(path).resolve())
            seen.add(path)
            n += 1
            if n % 200 == 0:
                progress(f"Looking for photos in {root}… {n:,} found", 0, 0)
            try:
                st = os.stat(path)
            except OSError:
                continue
            old = known.get(path)
            if old is None:
                lib.upsert_photo(folder["id"], path, st.st_size, st.st_mtime)
                added += 1
            elif old[1] != st.st_size or abs(old[2] - st.st_mtime) > 1.0:
                lib.upsert_photo(folder["id"], path, st.st_size, st.st_mtime)
                changed += 1
        gone = [pid for p, (pid, *_rest) in known.items() if p not in seen]
        if gone:
            lib.delete_photos(gone)
            removed += len(gone)
        lib.commit()
    return {"added": added, "changed": changed, "removed": removed, "missing_folders": missing_folders}


def scan_pending(lib: Library, engine_factory, stop: threading.Event, progress: Progress,
                 workers: int | None = None) -> dict:
    """Find the faces in every photo that hasn't been scanned yet."""
    todo = lib.pending_photos()
    total = len(todo)
    if not total:
        return {"scanned": 0, "faces": 0, "errors": 0}
    workers = workers or max(1, min(4, (os.cpu_count() or 2) - 1))
    local = threading.local()

    engine_factory()          # check the face models load before touching any photo

    def work(row):
        if stop.is_set():
            return row["id"], None, None
        eng = getattr(local, "engine", None)
        if eng is None:
            eng = local.engine = engine_factory()   # a failure here stops the scan (it's not the photo's fault)
        try:
            return row["id"], eng.analyze(row["path"]), None
        except Exception as e:                       # unreadable or damaged file
            return row["id"], None, e

    try:
        import cv2
        cv2.setNumThreads(1)       # we already work on several photos at once
    except Exception:
        pass

    done = faces = errors = 0
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for pid, res, err in _ordered(pool, work, todo, stop):
            if res is None and err is None:
                continue                              # skipped because we're stopping
            if res is not None:
                lib.save_scan_result(pid, True, res["width"], res["height"], res["taken"], res["faces"])
                faces += len(res["faces"])
            else:
                lib.save_scan_result(pid, False, 0, 0, None, [])
                errors += 1
            done += 1
            if done % 20 == 0 or done == total:
                lib.commit()
                rate = done / max(time.time() - t0, 0.001)
                left = (total - done) / rate if rate else 0
                progress(f"Finding faces: {done:,} of {total:,} photos ({faces:,} faces) · about {_fmt_time(left)} left",
                         done, total)
    lib.commit()
    if stop.is_set():
        raise Stopped()
    return {"scanned": done, "faces": faces, "errors": errors}


def _ordered(pool, fn, items, stop, ahead: int = 16):
    """Like pool.map, but stops submitting new work as soon as `stop` is set."""
    from collections import deque
    q = deque()
    it = iter(items)
    for _ in range(ahead):
        try:
            q.append(pool.submit(fn, next(it)))
        except StopIteration:
            break
    while q:
        fut = q.popleft()
        yield fut.result()
        if not stop.is_set():
            try:
                q.append(pool.submit(fn, next(it)))
            except StopIteration:
                pass


def _fmt_time(sec: float) -> str:
    if sec < 90:
        return "a minute"
    if sec < 3600:
        return f"{int(sec // 60)} minutes"
    return f"{sec / 3600:.1f} hours"


def regroup(lib: Library, progress: Progress | None = None) -> dict:
    """Put new faces in the albums of people you named, suggest unsure
    ones, and group the rest so you can name them."""
    progress = progress or (lambda *a: None)
    progress("Matching faces to the people you named…", 0, 0)
    con = lib.con
    ref_ids, refs, ref_people = lib.embeddings("state='confirmed' AND person_id IS NOT NULL")
    cand_ids, cand, _ = lib.embeddings("state IN ('unknown','auto')")
    rejects = lib.rejects_map()
    decisions = cluster.match_to_people(cand_ids, cand, ref_people, refs, rejects)

    # one person appears once per photo: keep the best match, ask about the rest
    photo_of = {r[0]: r[1] for r in con.execute(
        "SELECT id, photo_id FROM faces WHERE state IN ('unknown','auto','confirmed')")}
    taken: dict[tuple[int, int], float] = {}
    for fid, pid in con.execute("SELECT id, person_id FROM faces WHERE state='confirmed'"):
        taken[(photo_of.get(fid), pid)] = 9.0
    final = []
    for fid, pid, score, kind in sorted(decisions, key=lambda d: -d[2]):
        if kind == "auto":
            key = (photo_of.get(fid), pid)
            if key in taken:
                kind = "suggest"
            else:
                taken[key] = score
        final.append((fid, pid, score, kind))

    autos = [(pid, fid) for fid, pid, _s, k in final if k == "auto"]
    suggests = [(pid, score, fid) for fid, pid, score, k in final if k == "suggest"]
    nones = [(fid,) for fid, _p, _s, k in final if k == "none"]
    con.executemany("UPDATE faces SET person_id=?, state='auto', sugg_person=NULL, sugg_score=NULL, grp=NULL "
                    "WHERE id=?", autos)
    con.executemany("UPDATE faces SET person_id=NULL, state='unknown', sugg_person=?, sugg_score=? WHERE id=?",
                    suggests)
    con.executemany("UPDATE faces SET person_id=NULL, state='unknown', sugg_person=NULL, sugg_score=NULL "
                    "WHERE id=?", nones)
    con.commit()

    progress("Grouping faces that look alike…", 0, 0)
    un_ids, un, _ = lib.embeddings("state='unknown'")
    groups = cluster.group_faces(un_ids, un)
    con.execute("UPDATE faces SET grp=NULL WHERE grp IS NOT NULL")
    con.executemany("UPDATE faces SET grp=? WHERE id=?",
                    [(g, fid) for fid, g in groups.items() if g is not None])
    con.commit()
    lib.drop_empty_covers()
    return {"auto": len(autos), "suggest": len(suggests),
            "groups": len({g for g in groups.values() if g is not None})}


def full_scan(lib: Library, engine_factory, stop: threading.Event, progress: Progress) -> dict:
    """Find new photos, find their faces, and put the faces of people you
    named into their albums. "added_to" lists the albums that gained photos."""
    before = lib.album_photos()
    progress("Looking for new photos…", 0, 0)
    found = find_new_photos(lib, stop, progress)
    res = scan_pending(lib, engine_factory, stop, progress)
    grp = regroup(lib, progress)
    return {**found, **res, **grp, "added_to": lib.added_to_albums(before)}

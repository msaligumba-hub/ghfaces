"""Tests of the library, matching and grouping, with a stand-in face finder.

The stand-in reads which people are "in" a test photo from its file name
(e.g. "ana+ben_03.png") and gives each person a steady face description
with a little noise, like a real face model does across photos.
"""
from __future__ import annotations

import io
import zlib
import os
import sys
import threading
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ghfaces import cluster, scanner  # noqa: E402
from ghfaces.db import Library  # noqa: E402

RNG = np.random.default_rng(3)
PEOPLE = {n: RNG.normal(size=128) for n in ["ana", "ben", "cara", "dan", "eve"]}


def fake_emb(person: str, seed: int) -> np.ndarray:
    r = np.random.default_rng(seed)
    base = PEOPLE[person] / np.linalg.norm(PEOPLE[person])
    v = base + r.normal(size=128) * 0.055   # same person ~0.7 similar, others ~0
    return (v / np.linalg.norm(v)).astype(np.float32)


class FakeEngine:
    def analyze(self, path):
        stem = Path(path).stem
        if stem.startswith("broken"):
            raise OSError("cannot read")
        names, _, num = stem.partition("_")
        faces = []
        for i, n in enumerate(names.split("+")):
            if n == "none":
                continue
            buf = io.BytesIO()
            Image.new("RGB", (8, 8), (i * 40, 80, 120)).save(buf, "JPEG")
            faces.append({"x": 10 + 50 * i, "y": 10, "w": 40, "h": 40, "score": 0.95,
                          "emb": fake_emb(n, zlib.crc32(f"{stem}|{n}".encode())), "crop": buf.getvalue()})
        return {"width": 200, "height": 100, "taken": None, "faces": faces}


def make_photos(folder: Path, names: list[str]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for n in names:
        Image.new("RGB", (20, 10), (200, 100, 50)).save(folder / n)


def run(lib):
    stop = threading.Event()
    return scanner.full_scan(lib, FakeEngine, stop, lambda *a: None)


@pytest.fixture()
def lib(tmp_path):
    lb = Library(tmp_path / "lib.db")
    yield lb
    lb.close()


def test_scan_groups_and_naming(lib, tmp_path):
    photos = tmp_path / "Photos"
    make_photos(photos, [f"ana_{i}.png" for i in range(6)] + [f"ben_{i}.png" for i in range(4)]
                + [f"ana+ben_{i}.png" for i in range(3)] + ["none_0.png", "broken_0.jpg"])
    (photos / "notes.txt").write_text("not a photo")
    make_photos(photos / "Sub", ["cara_0.jpg", "cara_1.jpg", "eve_0.jpg"])
    fid, msg = lib.add_folder(photos)
    assert fid and not msg
    res = run(lib)
    assert res["added"] == 18 and res["errors"] == 1
    c = lib.counts()
    assert c["faces"] == 6 + 4 + 6 + 2 + 1
    groups = lib.unknown_groups()
    sizes = sorted((n for g, n, _ in groups if g is not None), reverse=True)
    assert sizes == [9, 7, 2]                     # ana, ben, cara; eve seen once
    assert groups[-1][0] is None and groups[-1][1] == 1

    # name the biggest group "Ana" and check her album
    g_ana = groups[0][0]
    ana_faces = [r["id"] for r in lib.faces_in_group(g_ana)]
    ana = lib.create_person("Ana")
    lib.assign_faces(ana_faces, ana)
    scanner.regroup(lib)
    assert len(lib.photos_of([ana])) == 9
    # the files were not moved or copied
    assert len(list(photos.rglob("*"))) == 20

    # a new photo of Ana goes straight into her album
    make_photos(photos, ["ana_99.png", "dan_0.png"])
    res = run(lib)
    assert len(lib.photos_of([ana])) == 10
    assert res["added_to"] == [("Ana", 1)]      # what the scan put in which album
    assert run(lib)["added_to"] == []           # nothing new, nothing reported
    assert lib.person(ana)["name"] == "Ana"

    # name Ben by typing "ben " (spacing and case are forgiven) and find photos of both
    g_ben = [g for g, n, _ in lib.unknown_groups() if g is not None and n == 7][0]
    ben = lib.create_person("ben ")
    lib.assign_faces([r["id"] for r in lib.faces_in_group(g_ben)], ben)
    assert lib.person_by_name("BEN")["id"] == ben
    together = lib.photos_of([ana, ben])
    assert len(together) == 3


def test_corrections(lib, tmp_path):
    photos = tmp_path / "P"
    make_photos(photos, [f"ana_{i}.png" for i in range(5)] + [f"ben_{i}.png" for i in range(5)])
    lib.add_folder(photos)
    run(lib)
    g1, g2 = [g for g, _n, _s in lib.unknown_groups() if g is not None]
    a = lib.create_person("Ana")
    lib.assign_faces([r["id"] for r in lib.faces_in_group(g1)], a)
    b = lib.create_person("Ben")
    lib.assign_faces([r["id"] for r in lib.faces_in_group(g2)], b)

    # "Not Ana": a face removed from Ana is never put back in her album
    one = lib.faces_of_person(a)[0]["id"]
    lib.reject_faces([one], a)
    scanner.regroup(lib)
    assert one not in [r["id"] for r in lib.faces_of_person(a)]
    assert len(lib.faces_of_person(a)) == 4

    # rename onto an existing name merges the two
    left = lib.rename_person(b, "ana")
    assert left == a
    assert lib.person(b) is None
    assert len(lib.faces_of_person(a)) == 9

    # removing a name sends the faces back to the unnamed faces
    lib.delete_person(a)
    assert lib.people() == []
    scanner.regroup(lib)
    assert lib.counts()["unknown"] == 10

    # hiding faces (strangers) keeps them out of the groups
    ids = [r["id"] for r in lib.faces_in_group(lib.unknown_groups()[0][0])]
    lib.hide_faces(ids)
    scanner.regroup(lib)
    assert lib.counts()["hidden"] == len(ids)
    assert all(g is None or n for g, n, _ in lib.unknown_groups())
    lib.unhide_faces(ids)
    assert lib.counts()["hidden"] == 0


def test_rescan_changes_and_folders(lib, tmp_path):
    root = tmp_path / "Pics"
    make_photos(root / "A", ["ana_0.png", "ana_1.png"])
    make_photos(root / "B", ["ben_0.png"])
    lib.add_folder(root / "A")
    run(lib)
    assert lib.counts()["photos"] == 2
    # adding the parent folder takes over the subfolder without losing anything
    lib.add_folder(root)
    assert len(lib.folders()) == 1
    _, msg = lib.add_folder(root / "B")
    assert "already included" in msg
    res = run(lib)
    assert res["added"] == 1 and lib.counts()["photos"] == 3
    # a deleted photo disappears from the app on the next scan
    os.remove(root / "A" / "ana_0.png")
    res = run(lib)
    assert res["removed"] == 1 and lib.counts()["photos"] == 2
    # an unplugged drive: photos are kept, not deleted
    lib.add_folder(tmp_path / "USB")
    res = run(lib)
    assert res["missing_folders"] and lib.counts()["photos"] == 2
    # removing a folder forgets its photos but leaves the files
    for f in lib.folders():
        lib.remove_folder(f["id"])
    assert lib.counts()["photos"] == 0
    assert (root / "A" / "ana_1.png").exists()


def test_suggestions_and_one_person_per_photo():
    base = np.random.default_rng(1).normal(size=128).astype(np.float32)
    refs = cluster.normalize(np.vstack([base + np.random.default_rng(i).normal(size=128) * 0.05
                                        for i in range(5)]))
    near = cluster.normalize((base + np.random.default_rng(50).normal(size=128) * 0.05)[None])
    far = cluster.normalize(np.random.default_rng(60).normal(size=(1, 128)))
    # a face halfway between: should be a suggestion, not automatic
    other = np.random.default_rng(70).normal(size=128)
    b = base / np.linalg.norm(base)
    other = other - other.dot(b) * b
    other = other / np.linalg.norm(other)
    mid = cluster.normalize((0.38 * b + np.sqrt(1 - 0.38 ** 2) * other)[None])
    out = cluster.match_to_people(np.array([1, 2, 3]), np.vstack([near, far, mid]),
                                  [7] * 5, refs)
    kinds = {fid: k for fid, _p, _s, k in out}
    assert kinds == {1: "auto", 2: "none", 3: "suggest"}
    # rejected person is never chosen
    out = cluster.match_to_people(np.array([1]), near, [7] * 5, refs, rejects={1: {7}})
    assert out[0][3] == "none"


def test_grouping_handles_empty_and_single():
    assert cluster.group_faces(np.array([], dtype=np.int64), np.zeros((0, 128), np.float32)) == {}
    g = cluster.group_faces(np.array([5]), np.ones((1, 128), np.float32))
    assert g == {5: None}


def test_photos_are_read_the_right_way_up(tmp_path):
    from ghfaces.engine import load_image
    img = Image.new("RGB", (400, 200), (10, 20, 30))
    exif = Image.Exif()
    exif[274] = 6                                   # "rotate 90°", as phones save portrait photos
    exif[306] = "2024:05:01 10:20:30"
    p = tmp_path / "portrait.jpg"
    img.save(p, exif=exif)
    arr, w, h, scale, taken = load_image(p, max_side=100)
    assert (w, h) == (200, 400)                     # full size, upright
    assert arr.shape[:2] == (100, 50)               # scaled for face finding
    assert scale == pytest.approx(4.0)
    assert taken == "2024-05-01 10:20:30"


def test_missing_models_stop_the_scan_without_marking_photos(lib, tmp_path):
    make_photos(tmp_path / "P", ["ana_0.png"])
    lib.add_folder(tmp_path / "P")

    def broken():
        raise RuntimeError("Face model missing")
    with pytest.raises(RuntimeError):
        scanner.full_scan(lib, broken, threading.Event(), lambda *a: None)
    assert lib.counts()["scanned"] == 0          # the photo will be scanned once the models are back


def test_update_check(monkeypatch):
    import json as _json
    from ghfaces import updater
    good = "https://github.com/msaligumba-hub/ghfaces/releases/download/v1.2.0/GHFaces-Setup-1.2.0.exe"
    release = {"tag_name": "v1.2.0", "body": "New: something.\n\n**Windows:** download GHFaces-Setup-1.2.0.exe below",
               "assets": [{"name": "GHFaces-Setup-1.2.0.exe", "browser_download_url": good, "size": 5}]}
    monkeypatch.setattr(updater, "_get", lambda url, timeout=15: _json.dumps(release).encode())
    info = updater.check("1.1.0")
    assert info["version"] == "1.2.0" and info["url"] == good
    assert updater.clean_notes(info["notes"]) == "New: something."
    assert updater.check("1.2.0") is None and updater.check("1.10.0") is None
    release["assets"][0]["browser_download_url"] = "https://evil.example/GHFaces-Setup.exe"
    assert updater.check("1.1.0") is None

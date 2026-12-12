"""Tests with the real face models and real face photos.

Runs on GitHub (where tools/get_models.py and the workflow fetch the models
and four photos from OpenCV's test data); skipped when they're missing.
"""
from __future__ import annotations

import shutil
import sys
import threading
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ghfaces import config, engine, scanner  # noqa: E402
from ghfaces.db import Library  # noqa: E402

FACES = Path(__file__).resolve().parent / "faces"
need = pytest.mark.skipif(not (engine.models_ready() and (FACES / "Alvaro_Uribe_0028.jpg").is_file()),
                          reason="face models or test photos not downloaded")


@need
def test_same_person_is_closer_than_strangers():
    eng = engine.FaceEngine()
    emb = {}
    for p in sorted(FACES.glob("*.jpg")):
        res = eng.analyze(p)
        assert len(res["faces"]) >= 1, p.name
        biggest = max(res["faces"], key=lambda f: f["w"] * f["h"])
        emb[p.stem] = biggest["emb"]
    same = float(np.dot(emb["Alvaro_Uribe_0028"], emb["Alvaro_Uribe_0029"]))
    others = [float(np.dot(emb["Alvaro_Uribe_0028"], emb[k])) for k in emb if not k.startswith("Alvaro")]
    print("same person:", round(same, 3), "different people:", [round(o, 3) for o in others])
    assert same >= config.MATCH_SUGGEST
    assert max(others) < config.MATCH_SUGGEST


@need
def test_real_scan_groups_the_same_person(tmp_path):
    folder = tmp_path / "photos"
    folder.mkdir()
    for p in FACES.glob("*.jpg"):
        shutil.copy(p, folder / p.name)
    lib = Library(tmp_path / "lib.db")
    lib.add_folder(folder)
    res = scanner.full_scan(lib, engine.FaceEngine, threading.Event(), lambda *a: None)
    assert res["scanned"] == 4 and res["faces"] >= 4
    groups = [g for g, n, _ in lib.unknown_groups() if g is not None]
    assert groups, "the two photos of the same man should form a group"
    paths = {Path(r["path"]).name for r in lib.faces_in_group(groups[0])}
    assert paths == {"Alvaro_Uribe_0028.jpg", "Alvaro_Uribe_0029.jpg"}
    # name him; a third photo of him would now go straight to his album
    pid = lib.create_person("Alvaro")
    lib.assign_faces([r["id"] for r in lib.faces_in_group(groups[0])], pid)
    shutil.copy(FACES / "Alvaro_Uribe_0029.jpg", folder / "copy_of_alvaro.jpg")
    scanner.full_scan(lib, engine.FaceEngine, threading.Event(), lambda *a: None)
    assert len(lib.photos_of([pid])) == 3
    lib.close()

"""Download the two face models into ./models and check them.

Used by the build on GitHub (the installer carries the models, so the app
never downloads anything to find faces). Run: python tools/get_models.py
"""
from __future__ import annotations

import hashlib
import sys
import urllib.request
from pathlib import Path

COMMIT = "48b10fa505aeb51fbd127fc60a5c660040e823b7"   # opencv/opencv_zoo, Oct 2026
BASE = f"https://media.githubusercontent.com/media/opencv/opencv_zoo/{COMMIT}/models"
MODELS = {
    "face_detection_yunet_2023mar.onnx": (
        f"{BASE}/face_detection_yunet/face_detection_yunet_2023mar.onnx",
        "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4", 232589),
    "face_recognition_sface_2021dec.onnx": (
        f"{BASE}/face_recognition_sface/face_recognition_sface_2021dec.onnx",
        "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79", 38696353),
}


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    out = Path(__file__).resolve().parent.parent / "models"
    out.mkdir(exist_ok=True)
    for name, (url, digest, size) in MODELS.items():
        dest = out / name
        if dest.is_file() and dest.stat().st_size == size and sha256(dest) == digest:
            print(f"ok      {name}")
            continue
        print(f"get     {name}")
        req = urllib.request.Request(url, headers={"User-Agent": "ghfaces-build"})
        with urllib.request.urlopen(req, timeout=300) as r:
            dest.write_bytes(r.read())
        got = sha256(dest)
        if got != digest:
            dest.unlink()
            print(f"WRONG FILE for {name}: {got}")
            return 1
        print(f"checked {name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

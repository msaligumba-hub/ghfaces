"""Paths, version and settings for GH Faces.

Everything GH Faces learns about your photos (the face list, names and
thumbnails) is kept in one folder on this computer:

    Windows: %LOCALAPPDATA%\\GH Faces
    Others:  ~/.local/share/GH Faces

Your photos themselves are never moved, copied, renamed or changed.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

APP_NAME = "GH Faces"
GITHUB_REPO = "msaligumba-hub/ghfaces"

if getattr(sys, "frozen", False):           # running from the installed .exe
    APP_DIR = Path(sys.executable).resolve().parent
    RES_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR))
else:                                         # running from source
    APP_DIR = Path(__file__).resolve().parent.parent
    RES_DIR = APP_DIR


def _read_version() -> str:
    for base in (RES_DIR, APP_DIR):
        try:
            return str(json.loads((base / "version.json").read_text(encoding="utf-8"))["version"])
        except Exception:
            pass
    return "0.0.0"


APP_VERSION = _read_version()

if os.environ.get("GHFACES_DATA"):            # used by the tests
    DATA_DIR = Path(os.environ["GHFACES_DATA"])
elif sys.platform == "win32":
    DATA_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home())) / APP_NAME
else:
    DATA_DIR = Path.home() / ".local" / "share" / APP_NAME

DB_FILE = DATA_DIR / "library.db"
THUMB_DIR = DATA_DIR / "thumbs"
SETTINGS_FILE = DATA_DIR / "settings.json"
LOG_FILE = DATA_DIR / "error_log.txt"

MODELS_DIR = Path(os.environ.get("GHFACES_MODELS") or (RES_DIR / "models"))
DETECTOR_MODEL = MODELS_DIR / "face_detection_yunet_2023mar.onnx"
RECOGNIZER_MODEL = MODELS_DIR / "face_recognition_sface_2021dec.onnx"

PHOTO_EXTS = {".jpg", ".jpeg", ".jpe", ".png", ".bmp", ".webp", ".tif", ".tiff", ".heic", ".heif"}

# ---- recognition tuning (cosine similarity between SFace embeddings) ----
# OpenCV's published threshold for "same person" with SFace is 0.363.
MATCH_AUTO = 0.42      # a new face joins a named person at or above this
MATCH_SUGGEST = 0.33   # between this and MATCH_AUTO it is only suggested ("Is this Ana?")
MATCH_MARGIN = 0.05    # best person must beat the second-best person by this much
GROUP_LINK = 0.45      # unnamed faces this similar are put in the same group
MIN_FACE_PX = 36       # smaller faces are too blurry to recognise reliably
MIN_DET_SCORE = 0.82   # detector confidence needed to keep a face
DETECT_MAX_SIDE = 2048 # photos are scaled down to this size for face finding


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    THUMB_DIR.mkdir(parents=True, exist_ok=True)


AUTO_SCAN_EVERY_MIN = 60   # while GH Faces is open, look for new photos this often

_DEFAULTS = {"check_updates": True, "auto_scan": True, "window": None}


def load_settings() -> dict:
    try:
        data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        return {**_DEFAULTS, **data}
    except Exception:
        return dict(_DEFAULTS)


def save_settings(s: dict) -> None:
    try:
        ensure_dirs()
        tmp = SETTINGS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(s, indent=2), encoding="utf-8")
        tmp.replace(SETTINGS_FILE)
    except Exception:
        pass

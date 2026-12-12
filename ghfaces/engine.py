"""Finding and describing faces, fully on this computer.

Two small, well-known models from the OpenCV project are used:
  * YuNet  (face_detection_yunet_2023mar.onnx, MIT licence) finds faces;
  * SFace  (face_recognition_sface_2021dec.onnx, Apache-2.0) turns each face
    into 128 numbers, so faces of the same person can be compared.
Both ship inside the app and run on the computer's processor. Nothing is
sent anywhere.
"""
from __future__ import annotations

import io
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from . import config

try:                                    # iPhone photos (.heic)
    import pillow_heif                  # type: ignore
    pillow_heif.register_heif_opener()
    HEIF_OK = True
except Exception:                       # pragma: no cover
    HEIF_OK = False

Image.MAX_IMAGE_PIXELS = 300_000_000   # big panoramas are fine; refuse absurd files

CROP_SIZE = 160


class ModelsMissing(RuntimeError):
    pass


def _exif_date(img: Image.Image) -> str | None:
    try:
        exif = img.getexif()
        val = None
        try:
            val = exif.get_ifd(0x8769).get(36867)      # DateTimeOriginal
        except Exception:
            pass
        val = val or exif.get(306)                     # DateTime
        if not val:
            return None
        val = str(val).strip().replace("\x00", "")
        if len(val) >= 19 and val[4] == ":" and val[7] == ":":
            return val[:4] + "-" + val[5:7] + "-" + val[8:10] + " " + val[11:19]
    except Exception:
        pass
    return None


def load_image(path: str | Path, max_side: int = config.DETECT_MAX_SIDE):
    """Open a photo the right way up, scaled to at most max_side pixels.

    Returns (rgb array, full width, full height, scale, date taken) where
    scale turns positions in the array back into full-size positions.
    """
    with Image.open(path) as img:
        taken = _exif_date(img)
        w0, h0 = img.size
        try:
            orient = img.getexif().get(274, 1)
        except Exception:
            orient = 1
        if orient in (5, 6, 7, 8):
            w0, h0 = h0, w0
        if img.format == "JPEG":
            img.draft("RGB", (max_side, max_side))  # decode at a smaller size: much faster
        img = ImageOps.exif_transpose(img)
        if img.mode != "RGB":
            img = img.convert("RGB")
        if max(img.size) > max_side:
            img.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        arr = np.asarray(img, dtype=np.uint8).copy()
    scale = max(w0, h0) / max(arr.shape[1], arr.shape[0])
    return arr, w0, h0, scale, taken


def face_crop_jpeg(rgb: np.ndarray, x: float, y: float, w: float, h: float,
                   size: int = CROP_SIZE) -> bytes:
    cx, cy = x + w / 2, y + h / 2
    side = max(w, h) * 1.5
    left = int(round(cx - side / 2))
    top = int(round(cy - side / 2 - h * 0.05))
    side_i = int(round(side))
    img = Image.fromarray(rgb)
    crop = img.crop((left, top, left + side_i, top + side_i)).resize((size, size), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    crop.save(buf, "JPEG", quality=85)
    return buf.getvalue()


class FaceEngine:
    """One per thread (the OpenCV models are not shared between threads)."""

    def __init__(self, detector: Path = config.DETECTOR_MODEL, recognizer: Path = config.RECOGNIZER_MODEL):
        import cv2
        for p in (detector, recognizer):
            if not Path(p).is_file():
                raise ModelsMissing(f"Face model missing: {p}")
        self.cv2 = cv2
        self.det = cv2.FaceDetectorYN.create(str(detector), "", (320, 320),
                                             config.MIN_DET_SCORE, 0.3, 5000)
        self.rec = cv2.FaceRecognizerSF.create(str(recognizer), "")

    def find_faces(self, rgb: np.ndarray) -> list[tuple[np.ndarray, np.ndarray]]:
        """Return [(detection row, embedding)] for an RGB image array."""
        bgr = np.ascontiguousarray(rgb[:, :, ::-1])
        h, w = bgr.shape[:2]
        self.det.setInputSize((w, h))
        _, dets = self.det.detect(bgr)
        out = []
        if dets is None:
            return out
        for d in dets:
            fw, fh, score = float(d[2]), float(d[3]), float(d[14])
            if min(fw, fh) < config.MIN_FACE_PX or score < config.MIN_DET_SCORE:
                continue
            aligned = self.rec.alignCrop(bgr, d)
            emb = self.rec.feature(aligned).reshape(-1).astype(np.float32)
            n = float(np.linalg.norm(emb)) or 1.0
            out.append((d, emb / n))
        return out

    def analyze(self, path: str | Path) -> dict:
        rgb, w0, h0, scale, taken = load_image(path)
        faces = []
        for d, emb in self.find_faces(rgb):
            x, y, w, h = (float(v) for v in d[:4])
            faces.append({
                "x": x * scale, "y": y * scale, "w": w * scale, "h": h * scale,
                "score": float(d[14]), "emb": emb,
                "crop": face_crop_jpeg(rgb, x, y, w, h),
            })
        return {"width": w0, "height": h0, "taken": taken, "faces": faces}


def models_ready() -> bool:
    return config.DETECTOR_MODEL.is_file() and config.RECOGNIZER_MODEL.is_file()

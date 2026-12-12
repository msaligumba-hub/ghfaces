"""GH Faces: find the people in your photos and keep an album for each.

Run from source:   python app.py
Quick check:       python app.py --selftest photo.jpg result.json
"""
from __future__ import annotations

import json
import sys
import traceback


def selftest(args: list[str]) -> int:
    """Load the face models, look at one photo, write what was found."""
    from ghfaces import engine
    out = {"ok": False}
    try:
        eng = engine.FaceEngine()
        if args:
            res = eng.analyze(args[0])
            out = {"ok": True, "faces": len(res["faces"]), "width": res["width"], "height": res["height"],
                   "embeddings": [[round(float(x), 5) for x in f["emb"]] for f in res["faces"]]}
        else:
            out = {"ok": True}
    except Exception as e:
        out = {"ok": False, "error": f"{e}\n{traceback.format_exc()}"}
    text = json.dumps(out)
    if len(args) > 1:
        with open(args[1], "w", encoding="utf-8") as f:
            f.write(text)
    else:
        print(text)
    return 0 if out["ok"] else 1


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == "--selftest":
        return selftest(sys.argv[2:])

    from PySide6.QtCore import QLockFile
    from PySide6.QtWidgets import QApplication, QMessageBox

    from ghfaces import config
    from ghfaces.main_window import MainWindow, _log

    app = QApplication(sys.argv)
    app.setApplicationName(config.APP_NAME)
    app.setOrganizationName("Greater Heights")
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("GreaterHeights.GHFaces")
        except Exception:
            pass

    config.ensure_dirs()
    lock = QLockFile(str(config.DATA_DIR / "running.lock"))
    if not lock.tryLock(100):
        QMessageBox.information(None, config.APP_NAME, "GH Faces is already open.")
        return 0

    def hook(kind, value, tb):
        text = "".join(traceback.format_exception(kind, value, tb))
        _log(text)
        try:
            QMessageBox.warning(None, config.APP_NAME, f"Something went wrong:\n\n{value}\n\n"
                                f"Details were saved in {config.LOG_FILE}")
        except Exception:
            pass
    sys.excepthook = hook

    win = MainWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())

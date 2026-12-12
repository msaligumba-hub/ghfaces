# PyInstaller recipe for GH Faces (one folder, no console window).
# Build:  python tools/get_models.py && pyinstaller ghfaces.spec
from PyInstaller.utils.hooks import collect_data_files

datas = [("version.json", "."), ("icon.ico", "."), ("THIRD_PARTY.txt", "."), ("models/*.onnx", "models")]
datas += collect_data_files("pillow_heif")

a = Analysis(
    ["app.py"],
    pathex=["."],
    datas=datas,
    hiddenimports=["pillow_heif"],
    excludes=["tkinter", "matplotlib", "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets",
              "PySide6.Qt3DCore", "PySide6.QtQuick", "PySide6.QtQml", "PySide6.QtMultimedia",
              "PySide6.QtCharts", "PySide6.QtDataVisualization", "PySide6.QtPdf", "PySide6.QtSql",
              "PySide6.QtNetwork", "PySide6.QtOpenGL", "PySide6.QtSvg"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="GH Faces",
    icon="icon.ico",
    console=False,
    upx=False,
    version=None,
)
coll = COLLECT(exe, a.binaries, a.datas, name="GH Faces", upx=False)

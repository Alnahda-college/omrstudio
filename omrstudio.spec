# PyInstaller spec for OMR Studio  ->  dist\OMR Studio\OMR Studio.exe
# Build with:  build.bat   (or: pyinstaller --noconfirm omrstudio.spec)
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH)
sys.path.insert(0, str(ROOT / "vendor" / "omrchecker"))  # so OMRChecker's `src` package can be collected

hidden = (
    collect_submodules("src")  # OMRChecker: processors are discovered dynamically
    + collect_submodules("screeninfo")
    + collect_submodules("omrstudio")
    + ["win32com", "win32com.client", "pythoncom", "pywintypes", "win32timezone", "pymupdf"]
)
datas = (
    collect_data_files("qtawesome")
    + collect_data_files("jsonschema_specifications")
    + [
        (str(ROOT / "assets"), "assets"),
        (str(ROOT / "vendor" / "omrchecker" / "LICENSE"), "vendor/omrchecker"),
        (str(ROOT / "THIRD_PARTY_NOTICES.md"), "."),
    ]
)

a = Analysis(
    [str(ROOT / "launcher.py")],
    pathex=[str(ROOT), str(ROOT / "vendor" / "omrchecker")],
    hiddenimports=hidden,
    datas=datas,
    excludes=[
        "matplotlib", "pandas", "tkinter", "IPython", "pytest", "PIL", "lxml",
        "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtQuick", "PySide6.QtQml",
        "PySide6.Qt3DCore", "PySide6.QtMultimedia", "PySide6.QtCharts", "PySide6.QtDataVisualization",
    ],
    noarchive=False,
)
# Drop large libraries the app never uses (video codecs, software OpenGL, MFC UI of pywin32).
UNUSED_BINARIES = ("opencv_videoio_ffmpeg", "opengl32sw", "mfc140u", "win32ui")
a.binaries = [b for b in a.binaries if not any(x in b[0].lower() for x in UNUSED_BINARIES)]

pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="OMR Studio",
    icon=str(ROOT / "assets" / "omrstudio.ico"),
    console=False,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="OMR Studio")

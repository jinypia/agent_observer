# PyInstaller spec for Agent Observer.
#
# Build (from the project root):
#     pyinstaller packaging/agent_observer.spec --noconfirm
# or just use packaging/build.ps1, which also builds the installer.
#
# Produces a **onedir** bundle in dist/AgentObserver/. onedir is deliberate: a
# onefile build unpacks the whole Qt runtime into %TEMP% on every launch, and
# this app exists to keep its own footprint invisible -- paying ~150 MB of disk
# churn each time it starts would be self-defeating. It also matters because the
# app is normally launched at sign-in and left in the tray.
#
# Two executables share one bundle:
#   AgentObserver.exe      windowed, no console -- the GUI
#   agent-observer-cli.exe console -- keeps --once / --watch usable, which a
#                          windowed exe cannot do because it has nowhere to print
import os
import sys

sys.path.insert(0, os.path.abspath("."))
from observer.version import EXE_NAME  # noqa: E402

# Qt modules this app never touches. Trimming matters here: the development
# venv carries PySide6 Addons (~630 MB installed), and without these excludes
# PyInstaller happily bundles 3D, multimedia and WebEngine payloads that no
# code path can reach.
#
# NOTE: QtNetwork must NOT be excluded -- observer/ui/single_instance.py uses
# QLocalServer/QLocalSocket for the one-instance lock.
EXCLUDES = [
    "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtQuick3D",
    "PySide6.QtQuickWidgets", "PySide6.QtQuickControls2",
    "PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets",
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick", "PySide6.QtWebSockets", "PySide6.QtWebChannel",
    "PySide6.QtWebView",
    "PySide6.QtSql", "PySide6.QtTest", "PySide6.QtDesigner",
    "PySide6.QtHelp", "PySide6.QtUiTools", "PySide6.QtSpatialAudio",
    "PySide6.QtCharts", "PySide6.QtDataVisualization", "PySide6.QtGraphs",
    "PySide6.QtSerialPort", "PySide6.QtSerialBus", "PySide6.QtNfc",
    "PySide6.QtBluetooth", "PySide6.QtPositioning", "PySide6.QtLocation",
    "PySide6.QtRemoteObjects", "PySide6.QtScxml", "PySide6.QtSensors",
    "PySide6.QtStateMachine", "PySide6.QtTextToSpeech",
    "PySide6.QtPdf", "PySide6.QtPdfWidgets", "PySide6.QtSvgWidgets",
    "PySide6.Qt3DCore", "PySide6.Qt3DRender", "PySide6.Qt3DAnimation",
    "PySide6.Qt3DExtras", "PySide6.Qt3DInput", "PySide6.Qt3DLogic",
    # NOTE: QtOpenGL / QtOpenGLWidgets are deliberately NOT excluded. pyqtgraph
    # imports them at module load even for 2D plots, and excluding them produced
    # a bundle that built cleanly and then raised ModuleNotFoundError the moment
    # either chart tab was opened. The self-test step in build.ps1 exists
    # because of exactly this.
    # Heavy, and nothing here imports them.
    "tkinter", "matplotlib", "scipy", "pandas", "IPython", "PIL",
    "pytest", "setuptools", "pip", "wheel",
]

DATAS = [
    ("../assets/app.ico", "assets"),
    ("../README.md", "."),
    ("../USER_MANUAL.md", "."),
    ("../docs", "docs"),
]

a = Analysis(
    ["../main.py"],
    pathex=[os.path.abspath(".")],
    binaries=[],
    datas=DATAS,
    # pyqtgraph resolves its Qt binding at import time, and numpy's core is
    # pulled in dynamically by it. Naming them keeps the charts working in a
    # frozen build.
    hiddenimports=[
        "PySide6.QtNetwork",       # single-instance lock
        "PySide6.QtOpenGL",        # pulled in by pyqtgraph
        "PySide6.QtOpenGLWidgets",
        "pyqtgraph",
        "numpy",
    ],
    excludes=EXCLUDES,
    noarchive=False,
)
pyz = PYZ(a.pure)

gui = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=EXE_NAME,
    icon="../assets/app.ico",
    version="version_info.txt",
    console=False,          # windowed: no console flash, and no console window
                            # whose closure would kill the app
    disable_windowed_traceback=False,
    upx=False,
)

cli = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="agent-observer-cli",
    icon="../assets/app.ico",
    version="version_info.txt",
    console=True,           # --once / --watch need somewhere to print
    upx=False,
)

coll = COLLECT(
    gui,
    cli,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name=EXE_NAME,
)

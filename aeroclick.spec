# PyInstaller recipe for AeroClick
#   python -m PyInstaller --noconfirm aeroclick.spec          -> dist/AeroClick.exe (single file)
#   set AEROCLICK_ONEDIR=1 first                              -> a portable folder that starts instantly
# AeroClick only needs QtCore/QtGui/QtWidgets + the Windows platform plugin,
# so everything else Qt drags along (QML/Quick, PDF, Qt networking,
# software OpenGL, image plugins, translations) is filtered out here.

import os

ONEDIR = os.environ.get("AEROCLICK_ONEDIR") == "1"

EXCLUDE_MODULES = [
    "PySide6.QtNetwork", "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtPdf",
    "PySide6.QtSvg", "PySide6.QtOpenGL", "PySide6.QtDBus",
    "tkinter", "unittest", "pydoc", "doctest",
]

# dropped if any of these appear in the (lower-cased) file path
DROP = [
    "opengl32sw", "d3dcompiler",
    "qt6quick", "qt6qml", "qt6pdf", "qt6network", "qt6svg", "qt6virtualkeyboard",
    "qt6opengl", "qt6dbus",
    "libcrypto-3-x64", "libssl-3-x64",  # Qt's own OpenSSL copy (Python's is kept for updates)
    "translations",
    "plugins/imageformats", "plugins\\imageformats",
    "plugins/tls", "plugins\\tls",
    "plugins/networkinformation", "plugins\\networkinformation",
    "plugins/platforminputcontexts", "plugins\\platforminputcontexts",
    "plugins/iconengines", "plugins\\iconengines",
    "plugins/generic", "plugins\\generic",
    "qdirect2d", "qminimal", "qoffscreen",
]


def keep(entry):
    path = (entry[0] + "|" + entry[1]).lower()
    return not any(d in path for d in DROP)


a = Analysis(
    ["aero_clicker.py"],
    excludes=EXCLUDE_MODULES,
    # pynput picks its backend at runtime, so name the Windows one explicitly
    hiddenimports=["pynput.keyboard._win32", "pynput.mouse._win32", "pynput._util.win32",
                   "pynput._util.win32_vks"],
    optimize=1,
)
a.binaries = [b for b in a.binaries if keep(b)]
a.datas = [d for d in a.datas if keep(d)]

pyz = PYZ(a.pure)

# shown by the bootloader instantly, while the app unpacks/loads
splash = Splash(
    "splash.png",
    binaries=a.binaries,
    datas=a.datas,
    text_pos=(22, 286),
    text_size=10,
    text_font="Segoe UI",
    text_color="white",
    text_default="Starting AeroClick…",
    always_on_top=True,
)

common = dict(name="AeroClick", icon="aeroclick.ico", console=False,
              upx=False)  # UPX makes antivirus false positives much more likely

if ONEDIR:
    exe = EXE(pyz, a.scripts, splash, [], exclude_binaries=True, **common)
    coll = COLLECT(exe, splash.binaries, a.binaries, a.datas, name="AeroClick", upx=False)
else:
    exe = EXE(pyz, a.scripts, splash, splash.binaries, a.binaries, a.datas, **common)

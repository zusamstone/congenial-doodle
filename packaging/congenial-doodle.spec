# Builds "Congenial Doodle.exe" with PyInstaller. Run packaging/build.py, not this file.
import sys
from pathlib import Path

from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo, VarStruct,
    VSVersionInfo,
)

ROOT = Path(SPECPATH).parent
NAME = "Congenial Doodle"
sys.path.insert(0, str(ROOT / "backend"))
from utils.config import settings  # noqa: E402

numbers = tuple(int(part) for part in settings.VERSION.split(".")) + (0,)
facts = {
    "ProductName": NAME, "FileDescription": NAME, "ProductVersion": settings.VERSION,
    "FileVersion": settings.VERSION, "OriginalFilename": f"{NAME}.exe",
}
version = VSVersionInfo(
    ffi=FixedFileInfo(filevers=numbers, prodvers=numbers),
    kids=[
        StringFileInfo([StringTable("040904B0", [StringStruct(k, v) for k, v in facts.items()])]),
        VarFileInfo([VarStruct("Translation", [1033, 1200])]),
    ],
)

analysis = Analysis(
    [str(ROOT / "backend" / "launch.py")],
    pathex=[str(ROOT / "backend")],
    datas=[(str(ROOT / "frontend" / "dist"), "frontend/dist")],
    # Loaded by name while running, so the build can't see them.
    hiddenimports=["aiosqlite", "sqlalchemy.dialects.sqlite.aiosqlite"],
    excludes=["tkinter"],
)
# The window library also brings its parts for Android and for other processors.
UNUSED = ("pywebview-android.jar", "win-arm64", "win-x86")
analysis.datas = [entry for entry in analysis.datas if not any(u in entry[0] for u in UNUSED)]
analysis.binaries = [entry for entry in analysis.binaries if not any(u in entry[0] for u in UNUSED)]
executable = EXE(
    PYZ(analysis.pure),
    analysis.scripts,
    exclude_binaries=True,
    name=NAME,
    icon=str(ROOT / "packaging" / "icon.ico"),
    version=version,
    console=False,
    # Compressing program files makes virus scanners suspicious.
    upx=False,
)
COLLECT(executable, analysis.binaries, analysis.datas, name=NAME, upx=False)

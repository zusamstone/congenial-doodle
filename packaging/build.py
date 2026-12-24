"""
Builds the Windows program and its installer: dist/Congenial-Doodle-Setup.exe.

Needs Windows, Python 3.11+, Node.js 22.12+ and Inno Setup 6. Run it with the Python
that has backend/requirements-build.lock installed.
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from utils.config import settings  # noqa: E402


def run(*command: str, folder: Path = ROOT) -> None:
    print(">", *command, flush=True)
    subprocess.run(command, cwd=folder, check=True)


def find_inno_setup() -> str:
    folders = [os.environ.get("ProgramFiles(x86)", ""), os.environ.get("ProgramFiles", ""),
               str(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs")]
    paths = [Path(folder) / "Inno Setup 6" / "ISCC.exe" for folder in folders if folder]
    found = shutil.which("ISCC") or next((str(path) for path in paths if path.is_file()), None)
    if not found:
        sys.exit("Inno Setup 6 is needed. Get it with: winget install JRSoftware.InnoSetup")
    return found


def main() -> None:
    if sys.platform != "win32":
        sys.exit("The Windows program can only be built on Windows.")
    inno_setup = find_inno_setup()
    npm = shutil.which("npm") or sys.exit("Node.js 22.12 or newer is needed.")
    run(npm, "ci", "--no-audit", "--no-fund", folder=ROOT / "frontend")
    run(npm, "run", "build", folder=ROOT / "frontend")
    run(sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
        "packaging/congenial-doodle.spec")
    run(inno_setup, "/Q", f"/DVersion={settings.VERSION}", "packaging/installer.iss")
    print("Built", ROOT / "dist" / "Congenial-Doodle-Setup.exe")


if __name__ == "__main__":
    main()

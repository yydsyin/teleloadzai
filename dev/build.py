"""Build Teleloadzai's two downloads (decision 16, roadmap step 6).

    python dev/build.py

  1. a build Python of its own (build/venv) with the pinned pywebview and
     PyInstaller -- the user's Python and the app's own packages are not touched;
  2. PyInstaller, folder mode: dist/app/Teleloadzai/ (Teleloadzai.exe + _internal/);
  3. the installer's sites list, made from platforms.py (build/sites.iss);
  4. Inno Setup 7 (dev/installer.iss) -> dist/release/Teleloadzai-setup.exe;
  5. the same folder zipped -> dist/release/Teleloadzai.zip (portable).

build/ and dist/ are ours alone (in .gitignore). PyInstaller empties its own
output folder; this script writes every other file to a .tmp first and renames
it only when complete. It deletes nothing outside build/ and dist/.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build"
DIST = ROOT / "dist"
APP_OUT = DIST / "app"
RELEASE = DIST / "release"
VENV = BUILD / "venv"
PINNED = ["pywebview==6.2.1", "pyinstaller==6.22.3"]

sys.path.insert(0, str(ROOT))
from teleloadzai.config import APP_NAME, APP_REPO, APP_VERSION   # noqa: E402
from teleloadzai.setup_tools import installer_sites                # noqa: E402

PACKAGE = ROOT / "teleloadzai"
ICON = PACKAGE / "icon" / "teleloadzai.ico"
SMALL_IMAGE = PACKAGE / "icon" / "teleloadzai.png"


def say(text: str) -> None:
    print(f"== {text}", flush=True)


def run(command: list[str], **kwargs) -> None:
    finished = subprocess.run(command, **kwargs)
    if finished.returncode != 0:
        raise SystemExit(f"FAILED ({finished.returncode}): {' '.join(map(str, command))}")


def build_python() -> Path:
    python = VENV / "Scripts" / "python.exe"
    if not python.is_file():
        say("making the build Python (build/venv)")
        run([sys.executable, "-m", "venv", str(VENV)])
    run([str(python), "-m", "pip", "install", "--quiet", "--disable-pip-version-check", *PINNED])
    return python


def inno_compiler() -> Path:
    places = [Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 7" / "ISCC.exe",
              Path(os.environ.get("ProgramFiles", "")) / "Inno Setup 7" / "ISCC.exe",
              Path(os.environ.get("ProgramFiles(x86)", "")) / "Inno Setup 7" / "ISCC.exe"]
    found = next((p for p in places if p.is_file()), None) or (
        Path(shutil.which("ISCC")) if shutil.which("ISCC") else None)
    if found is None:
        raise SystemExit("Inno Setup 7 is not installed: winget install --id JRSoftware.InnoSetup.7 -e --scope user")
    return found


def write_new(path: Path, write) -> None:
    tmp = path.with_name(path.name + ".tmp")
    write(tmp)
    os.replace(tmp, path)


def package_app(python: Path) -> Path:
    say("PyInstaller: the app folder")
    data = [(PACKAGE / "web", "teleloadzai/web"),
            (PACKAGE / "texts", "teleloadzai/texts"),
            (PACKAGE / "signs.json", "teleloadzai")]
    command = [str(python), "-m", "PyInstaller", "--noconfirm", "--clean", "--onedir", "--windowed",
               "--name", APP_NAME, "--icon", str(ICON),
               "--paths", str(ROOT), "--collect-submodules", "teleloadzai",
               "--distpath", str(APP_OUT), "--workpath", str(BUILD / "pyinstaller"),
               "--specpath", str(BUILD)]
    for source, target in data:
        command += ["--add-data", f"{source}{os.pathsep}{target}"]
    command.append(str(ROOT / "Teleloadzai.pyw"))
    run(command, cwd=str(BUILD))
    folder = APP_OUT / APP_NAME
    if not (folder / f"{APP_NAME}.exe").is_file():
        raise SystemExit(f"FAILED: no {APP_NAME}.exe in {folder}")
    return folder


def sites_include() -> Path:
    """The sites page's list, from the same rule the app uses (setup_tools)."""
    lines = ["procedure AddSites(Page: TInputOptionWizardPage; Ids: TStringList);", "begin"]
    for site_id, name in installer_sites():
        quoted = name.replace("'", "''")
        lines.append(f"  Page.Add('{quoted}'); Ids.Add('{site_id}');")
    lines.append("end;")
    target = BUILD / "sites.iss"
    write_new(target, lambda p: p.write_text("\n".join(lines) + "\n", encoding="utf-8-sig"))
    return target


def make_setup(folder: Path, sites: Path) -> Path:
    say("Inno Setup: the setup file")
    RELEASE.mkdir(parents=True, exist_ok=True)
    defines = {"AppName": APP_NAME, "AppVersion": APP_VERSION, "AppRepo": APP_REPO,
               "SrcDir": str(folder), "OutDir": str(RELEASE), "IconFile": str(ICON),
               "SmallImage": str(SMALL_IMAGE), "SitesFile": str(sites)}
    run([str(inno_compiler()), "/Q", *[f"/D{k}={v}" for k, v in defines.items()],
         str(ROOT / "dev" / "installer.iss")])
    return RELEASE / f"{APP_NAME}-setup.exe"


def make_zip(folder: Path) -> Path:
    say("the portable zip")
    target = RELEASE / f"{APP_NAME}.zip"

    def write(tmp: Path) -> None:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
            for path in sorted(folder.rglob("*")):
                if path.is_file():
                    archive.write(path, Path(APP_NAME) / path.relative_to(folder))
    write_new(target, write)
    return target


def describe(path: Path) -> str:
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return f"{path.name}  {path.stat().st_size / 1048576:.1f} MB  sha256 {digest}"


def main() -> None:
    if not ICON.is_file():
        raise SystemExit("No icon: run python dev/make_icon.py first")
    BUILD.mkdir(exist_ok=True)
    python = build_python()
    folder = package_app(python)
    setup = make_setup(folder, sites_include())
    archive = make_zip(folder)
    say(f"{APP_NAME} {APP_VERSION} ready in {RELEASE}")
    for path in (setup, archive):
        print("  " + describe(path))


if __name__ == "__main__":
    main()

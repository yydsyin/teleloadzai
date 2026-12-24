"""Build Teleloadzai's two downloads (decision 16, roadmap step 6).

    python dev/build.py

  1. a build Python of its own (build/venv) with the pinned pywebview and
     PyInstaller -- the user's Python and the app's own packages are not touched;
  2. PyInstaller, folder mode: dist/app/Teleloadzai/ (Teleloadzai.exe + _internal/);
  3. Inno Setup 7 (dev/installer.iss) -> dist/release/Teleloadzai-setup.exe;
  4. the same folder zipped -> dist/release/Teleloadzai.zip (portable).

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
            (PACKAGE / "signs.json", "teleloadzai"),
            (ICON, "teleloadzai/icon")]          # near the clock, when hidden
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
    # The zip downloaded and unpacked by Windows marks every file "from the
    # internet", and .NET then refuses the window's library: the app did not
    # start at all (hunt of 2026-12-23). Microsoft's own switch for it.
    write_new(folder / f"{APP_NAME}.exe.config", lambda tmp: tmp.write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n<configuration>\n  <runtime>\n'
        '    <loadFromRemoteSources enabled="true"/>\n  </runtime>\n</configuration>\n', encoding="utf-8"))
    return folder


# Built with these, not shipped inside: their licence is not ours to give.
NOT_SHIPPED = {"pip", "setuptools", "wheel", "pyinstaller", "pyinstaller-hooks-contrib", "altgraph", "pefile",
               "packaging", "pywin32-ctypes"}


def add_licences(python: Path, folder: Path) -> None:
    """Our licence, and those of what is packed inside (Python, pywebview and
    its libraries ask for their notice in every copy; hunt of 2026-12-23)."""
    say("the licences")
    shutil.copyfile(ROOT / "LICENSE", folder / "LICENSE.txt")
    parts, named = [], []
    base = subprocess.run([str(python), "-c", "import sys; print(sys.base_prefix)"],
                          capture_output=True, text=True, check=True).stdout.strip()
    parts.append(("Python", (Path(base) / "LICENSE.txt").read_text(encoding="utf-8", errors="replace")))
    site = python.parents[1] / "Lib" / "site-packages"
    for info in sorted(site.glob("*.dist-info"), key=lambda i: i.name.lower()):
        name = info.name.removesuffix(".dist-info")
        if name.rsplit("-", 1)[0].replace("_", "-").lower() in NOT_SHIPPED:
            continue
        texts = [f for f in sorted(info.rglob("*")) if f.is_file()
                 and f.name.lower().startswith(("licen", "copying", "notice", "authors"))]
        meta = (info / "METADATA").read_text(encoding="utf-8", errors="replace").split("\n\n", 1)[0]
        said = [line for line in meta.splitlines() if line.startswith(("License", "Classifier: License", "Home-page", "Project-URL"))]
        parts.append((name, "\n\n".join(f.read_text(encoding="utf-8", errors="replace") for f in texts) or "\n".join(said)))
        named.append(name + ("" if texts else " (no file: what it says of itself)"))
    if not any(n.lower().startswith("pywebview") for n in named):
        raise SystemExit(f"FAILED: pywebview's licence was not found in {site}")
    line = "=" * 72
    write_new(folder / "THIRD-PARTY-LICENCES.txt", lambda tmp: tmp.write_text(
        f"{APP_NAME} contains these projects. The video programs it installs keep their own licences: see About.\n\n"
        + "\n\n".join(f"{line}\n{n}\n{line}\n\n{text.strip()}" for n, text in parts) + "\n", encoding="utf-8"))
    print("  Python, " + ", ".join(named))


def make_setup(folder: Path) -> Path:
    say("Inno Setup: the setup file")
    RELEASE.mkdir(parents=True, exist_ok=True)
    defines = {"AppName": APP_NAME, "AppVersion": APP_VERSION, "AppRepo": APP_REPO,
               "SrcDir": str(folder), "OutDir": str(RELEASE), "IconFile": str(ICON),
               "SmallImage": str(SMALL_IMAGE)}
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
    add_licences(python, folder)
    setup = make_setup(folder)
    archive = make_zip(folder)
    say(f"{APP_NAME} {APP_VERSION} ready in {RELEASE}")
    for path in (setup, archive):
        print("  " + describe(path))


if __name__ == "__main__":
    main()

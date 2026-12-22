"""Buduje paczkę testową Windows x64 z lokalnego środowiska Pythona."""

import argparse
import hashlib
from importlib.metadata import distributions, version
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
from zipfile import ZIP_DEFLATED, ZipFile


TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parents[1]
DIST = ROOT / "pup_panel" / "dist"


def include_notices(bundle, notices):
    target = bundle / "Licencje"
    target.mkdir(exist_ok=True)
    for path in sorted(notices.glob("*.txt")):
        shutil.copy2(path, target / path.name)
    shutil.copy2(Path(sys.base_prefix) / "LICENSE.txt", target / "Python.txt")
    for distribution in distributions():
        name = distribution.metadata["Name"]
        if not name or not name.lower().startswith(("xlsxwriter", "pyside6", "shiboken6", "winrt", "pyinstaller")):
            continue
        for file in distribution.files or ():
            if file.name.upper().startswith(("LICENSE", "COPYING", "NOTICE")) and file.locate().is_file():
                shutil.copy2(file.locate(), target / f"{name}-{file.name}")
    qt = version("PySide6")
    (target / "Qt-zrodla.txt").write_text(
        f"Paczka używa Qt, PySide6 i Shiboken {qt} z publicznych pakietów PyPI.\n"
        "Biblioteki są dynamiczne i dostarczone na warunkach GNU LGPL v3.\n"
        f"Kod źródłowy Qt: https://download.qt.io/official_releases/qt/{qt.rsplit('.', 1)[0]}/{qt}/single/\n"
        f"Kod źródłowy PySide6 i Shiboken: https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-{qt}-src/\n"
        f"Wersja binarna PySide6 i informacje o pakiecie: https://pypi.org/project/PySide6/{qt}/\n\n"
        "Informacje o bibliotekach używanych przez Qt, w tym PDFium: https://doc.qt.io/qt-6/licenses-used-in-qt.html\n\n"
        "Aby użyć zmienionej biblioteki, zamknij program, zrób kopię paczki i podmień "
        "odpowiadające sobie pliki DLL i moduły PYD w folderze _internal na skompilowane "
        "dla tego samego Windows x64, wersji Pythona i zgodnego ABI Qt. Uruchom PUP-Panel.exe z tej kopii. "
        "Możesz również przebudować paczkę ze źródeł projektu według instrukcji z README.\n",
        encoding="utf-8",
    )


def build(tag, notices):
    if sys.platform != "win32" or platform.machine().upper() not in ("AMD64", "X86_64"):
        raise SystemExit("Użyj Pythona x64 na Windows.")
    if not re.fullmatch(r"v\d+\.\d+\.\d+-test\.\d+", tag):
        raise SystemExit("Podaj tag w formacie v0.0.0-test.1.")
    build_dir = DIST / tag
    name = f"PUP-Panel-{tag}-Windows-x64"
    archive = DIST / f"{name}.zip"
    if archive.exists():
        raise SystemExit(f"Paczka {archive.name} już istnieje. Podaj nowy numer testu.")
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--onedir", "--windowed",
                    "--name", "PUP-Panel", "--paths", str(ROOT), "--distpath", str(build_dir),
                    "--workpath", str(build_dir / "work"), "--specpath", str(build_dir),
                    "--add-data", f"{ROOT / 'pup_panel' / 'assets' / 'icons' / '*.svg'}:pup_panel/assets/icons",
                    "--collect-submodules", "winrt", str(TOOLS / "windows_entry.py")], cwd=ROOT, check=True)
    bundle = build_dir / "PUP-Panel"
    shutil.copy2(TOOLS / "INSTRUKCJA-TEST.md", bundle / "INSTRUKCJA.md")
    include_notices(bundle, notices)
    files = sorted(file.relative_to(bundle) for file in bundle.rglob("*") if file.is_file())
    names = {path.name for path in files}
    python_dll = f"python{sys.version_info.major}{sys.version_info.minor}.dll"
    required = {"PUP-Panel.exe", python_dll, "Qt6Core.dll", "qwindows.dll", "Qt6Pdf.dll", "INSTRUKCJA.md"}
    if missing := required - names:
        raise RuntimeError(f"Paczka nie zawiera wymaganych plików: {', '.join(sorted(missing))}")
    if any(re.search(r"\.(?:sqlite\w*|db|bak|xlsx?|pdf|csv|png|jpe?g)(?:$|[-.])", path.name, re.I)
           for path in files):
        raise RuntimeError("Paczka zawiera plik w formacie danych, raportu lub zrzutu ekranu.")
    pending = archive.with_suffix(".zip.part")
    try:
        with ZipFile(pending, "w", ZIP_DEFLATED, compresslevel=6) as output:
            for path in files:
                output.write(bundle / path, Path(name) / path)
        with ZipFile(pending) as output:
            if bad_file := output.testzip():
                raise RuntimeError(f"Nieprawidłowy plik w ZIP: {bad_file}")
        pending.rename(archive)
    finally:
        pending.unlink(missing_ok=True)
    with archive.open("rb") as file:
        digest = hashlib.file_digest(file, "sha256").hexdigest()
    print(archive)
    print(f"SHA256 {digest}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tag")
    parser.add_argument("--notices", type=Path, required=True)
    args = parser.parse_args()
    if any(not (args.notices / name).is_file() for name in ("GPL-3.0.txt", "LGPL-3.0.txt", "PyWinRT-MIT.txt")):
        parser.error("Podaj katalog z plikami GPL-3.0.txt, LGPL-3.0.txt i PyWinRT-MIT.txt opisanymi w README.")
    build(args.tag, args.notices.resolve())

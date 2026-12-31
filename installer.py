"""Adds Papyrus to the Linux application menu and opens .pdfproj files with it:   python3 installer.py [--remove]

Run it beside the ``Papyrus`` folder made by ``pyinstaller main.spec``, or inside that folder.
Windows uses the installer built from ``release/windows/papyrus.iss``. Models, OCR and voices are
installed inside Papyrus, under Settings → AI Setup. Projects and settings are never touched.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys

ENTRY = """[Desktop Entry]
Name=Papyrus
Comment=Research workspace that keeps your documents on your computer
Exec="{program}" %f
Path={folder}
Icon={icon}
Terminal=false
Type=Application
Categories=Office;Education;
MimeType=application/x-papyrus-project;
"""
PROJECT_TYPE = """<?xml version="1.0" encoding="UTF-8"?>
<mime-info xmlns="http://www.freedesktop.org/standards/shared-mime-info">
  <mime-type type="application/x-papyrus-project">
    <comment>Papyrus project</comment>
    <sub-class-of type="application/vnd.sqlite3"/>
    <glob pattern="*.pdfproj" weight="80"/>
  </mime-type>
</mime-info>
"""


def data_home() -> str:
    return os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")


def places() -> tuple:
    return (os.path.join(data_home(), "applications", "papyrus_research.desktop"),
            os.path.join(data_home(), "icons", "papyrus_icon.png"),
            os.path.join(data_home(), "mime", "packages", "papyrus_research.xml"))


def tell_desktop() -> None:
    """Let file managers notice the change. Without these tools it happens at the next login."""
    entry, _icon, project_type = places()
    for command in (["update-mime-database", os.path.dirname(os.path.dirname(project_type))],
                    ["update-desktop-database", os.path.dirname(entry)]):
        if shutil.which(command[0]) and os.path.isdir(command[1]):
            subprocess.run(command, check=False)


def find_program(start: str) -> str:
    for candidate in ("Papyrus", os.path.join("Papyrus", "Papyrus"), os.path.join("dist", "Papyrus", "Papyrus")):
        path = os.path.join(start, candidate)
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return ""


def install(start: str) -> str:
    program = find_program(start)
    if not program:
        raise SystemExit("The Papyrus program was not found here. Build it first: pyinstaller main.spec")
    folder = os.path.dirname(program)
    entry, icon, project_type = places()
    for path in (entry, icon, project_type):
        os.makedirs(os.path.dirname(path), exist_ok=True)
    shutil.copy2(os.path.join(folder, "_internal", "icon.png"), icon)
    with open(entry, "w", encoding="utf-8") as handle:
        handle.write(ENTRY.format(program=program, folder=folder, icon=icon))
    os.chmod(entry, 0o755)
    with open(project_type, "w", encoding="utf-8") as handle:
        handle.write(PROJECT_TYPE)
    tell_desktop()
    return entry


def remove() -> None:
    for path in places():
        if os.path.exists(path):
            os.remove(path)
    tell_desktop()


if __name__ == "__main__":
    if not sys.platform.startswith("linux"):
        raise SystemExit("This script is for Linux. On Windows, run PapyrusSetup.exe.")
    if "--remove" in sys.argv:
        remove()
        print("Papyrus was removed from the application menu. Your projects and settings are untouched.")
    else:
        print("Added to the application menu:", install(os.path.dirname(os.path.abspath(__file__))))

"""Write THIRD_PARTY_NOTICES.txt from the packages installed now, and check that nothing is missing.

    python release/make_notices.py            write the file
    python release/make_notices.py --check    fail if a requirement has no licence information

``main.spec`` calls ``check_bundle`` so a build fails when it contains a package without a notice.
"""
from __future__ import annotations

import importlib.metadata as metadata
import json
import os
import re
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from typing import Dict, Iterable, List, Set

from packaging.requirements import Requirement

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUTPUT = os.path.join(ROOT, "THIRD_PARTY_NOTICES.txt")
BUILD_TOOLS = {"pyinstaller", "pyinstaller-hooks-contrib"}
# In the bundle although no requirement names them: build machinery and the packages it adds.
ALLOWED_EXTRA = {"pyinstaller", "pyinstaller-hooks-contrib", "pip", "setuptools", "wheel", "packaging", "altgraph"}
FORBIDDEN = {"pymupdf-layout": "its licence allows non-commercial use only", "pyarmor": "obfuscated builds conflict with the AGPL"}
LICENCE_FILE = re.compile(r"(licen[sc]e|copying|notice)", re.I)
TEXTS = {"pyside6": ("LGPL-3", "GPL-3"), "pyside6-essentials": ("LGPL-3", "GPL-3"), "pyside6-addons": ("LGPL-3", "GPL-3"),
         "shiboken6": ("LGPL-3", "GPL-3"), "tokenizers": ("Apache-2.0",), "flatbuffers": ("Apache-2.0",)}

OTHER = """\
Not Python packages
-------------------
Qt 6 (through PySide6): LGPL-3.0. Papyrus uses the unmodified Qt libraries as separate files in its
  program folder, so you can replace them with your own build. Source: https://download.qt.io/
Qt WebEngine: contains Chromium (BSD and other licences). Credits: https://doc.qt.io/qt-6/qtwebengine-licensing.html
FFmpeg: LGPL-2.1 or later in Qt Multimedia; the copy in PyAV also holds x264 and x265, which makes it
  GPL-2.0 or later. Source: https://ffmpeg.org/, https://www.videolan.org/developers/x264.html, https://x265.org/
OpenDeck 2.1.3 by Chris Glaske: AGPL-3.0. Source: https://github.com/chrisglaske/opendeck
  Changed for Papyrus; assets/opendeck/MODIFICATIONS.md lists every change with its date. Licence: assets/opendeck/LICENSE
  It includes Tailwind CSS 3.4.1 (MIT), Font Awesome Free 6.4.0 (icons CC BY 4.0, fonts OFL 1.1, code MIT; by
  @fontawesome, https://fontawesome.com) and the fonts Inter, Roboto, Playfair Display, Space Grotesk and Space Mono (OFL 1.1).
Quill 2.0.2, unchanged: BSD-3-Clause. It contains parchment, quill-delta, lodash, eventemitter3 and fast-diff.
Lucide icons: ISC, with parts from Feather (MIT).
Inter font for the program window: SIL Open Font License 1.1.
Web companion: React, React DOM and Scheduler (MIT); PDF.js (Apache-2.0, Mozilla Foundation).
English spelling dictionary: from the Chromium project, made from SCOWL by Kevin Atkinson.
English dictionary: Open English WordNet 2026, CC BY 4.0, derived from Princeton WordNet; converted for Papyrus.
Journal and retraction data: OpenAlex, DOAJ and Retraction Watch (Crossref), each CC0 1.0; selections made for Papyrus.
Methodology books: Creative Commons licences and changes are listed in assets/methodology/NOTICE.txt
The full texts follow after the Python packages.
"""
# Shown in full: heading -> file in the repository.
OTHER_TEXTS = {
    "OpenDeck: changes made for Papyrus": "assets/opendeck/MODIFICATIONS.md",
    "OpenDeck (and Papyrus): GNU Affero General Public License 3.0": "assets/opendeck/LICENSE",
    "Tailwind CSS": "release/licenses/Tailwind-CSS.txt",
    "Font Awesome Free": "assets/opendeck/vendor/fontawesome/LICENSE.txt",
    **{f"{name} font": f"assets/opendeck/vendor/fonts/{folder}/LICENSE.txt" for name, folder in (
        ("Inter", "inter"), ("Roboto", "roboto"), ("Playfair Display", "playfair-display"),
        ("Space Grotesk", "space-grotesk"), ("Space Mono", "space-mono"))},
    "Inter font (program window)": "assets/fonts/inter/LICENSE.txt",
    "Quill": "assets/quill/LICENSE.txt",
    "Packages inside Quill": "assets/quill/quill.js.LICENSE.txt",
    "Lucide icons": "assets/icons/lucide/LICENSE",
    "React, React DOM, Scheduler": "release/licenses/React.txt",
    "PDF.js": "release/licenses/Apache-2.0.txt",
    "English spelling dictionary": "qtwebengine_dictionaries/en-US-LICENSE.txt",
    "English dictionary": "assets/dictionary/LICENSE.txt",
    "Journal and retraction data": "assets/journal_data/README.txt",
    "Methodology books": "assets/methodology/NOTICE.txt",
}


def data_lines() -> List[str]:
    """Which copy of each open dataset is included."""
    with open(os.path.join(HERE, "data_sources.json"), encoding="utf-8") as handle:
        sources = json.load(handle)
    names = {"openalex": "OpenAlex journals", "doaj": "DOAJ journals", "retractions": "Retraction Watch", "dictionary": "Open English WordNet"}
    return [f"  {names[name]}: version {entry['version']}, data of {entry['data_date']}, {entry['rows']:,} entries"
            for name, entry in sorted(sources.items())]


def other_texts() -> List[str]:
    lines: List[str] = []
    for heading, path in OTHER_TEXTS.items():
        with open(os.path.join(ROOT, *path.split("/")), encoding="utf-8") as handle:
            lines += ["", "=" * 78, heading, "=" * 78, handle.read().strip()]
    return lines


def key(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def requirement_names() -> List[str]:
    names = []
    with open(os.path.join(ROOT, "requirements.txt"), encoding="utf-8") as handle:
        for line in handle:
            line = line.split("#")[0].strip()
            if line and key(Requirement(line).name) not in BUILD_TOOLS:
                names.append(Requirement(line).name)
    return names


def installed_closure(names: Iterable[str]) -> Dict[str, metadata.Distribution]:
    """The named packages and everything they need on this system."""
    found, waiting = {}, list(names)
    while waiting:
        name = waiting.pop()
        if key(name) in found:
            continue
        found[key(name)] = metadata.distribution(name)
        for text in found[key(name)].requires or []:
            need = Requirement(text)
            if need.marker is None or need.marker.evaluate({"extra": ""}):
                waiting.append(need.name)
    return found


def licence_name(dist: metadata.Distribution) -> str:
    info = dist.metadata
    short = info.get("License-Expression") or ""
    classes = [c.split("::")[-1].strip() for c in info.get_all("Classifier", []) if c.startswith("License ::")]
    first = (info.get("License") or "").strip().split("\n")[0].strip("# ")
    return short or (first if 0 < len(first) <= 80 else "") or "; ".join(classes)


def licence_texts(name: str, dist: metadata.Distribution) -> List[str]:
    texts = []
    for item in dist.files or []:
        path = str(item)
        if LICENCE_FILE.search(path.rsplit("/", 1)[-1]) and path.endswith(("LICENSE", ".txt", ".md", "COPYING", "NOTICE", ".rst")) \
                or ".dist-info/licenses/" in path:
            try:
                texts.append(item.locate().read_text(encoding="utf-8", errors="replace").strip())
            except (OSError, UnicodeError):
                continue
    for shipped in TEXTS.get(name, ()):
        with open(os.path.join(HERE, "licenses", shipped + ".txt"), encoding="utf-8") as handle:
            texts.append(handle.read().strip())
    own = (dist.metadata.get("License") or "").strip()
    if not texts and "\n" in own:
        texts.append(own)
    return [text for text in dict.fromkeys(texts) if text]


def write(path: str = OUTPUT) -> Dict[str, metadata.Distribution]:
    packages = installed_closure(requirement_names())
    unknown = [name for name, dist in packages.items() if not licence_name(dist) and not licence_texts(name, dist)]
    if unknown:
        raise SystemExit("No licence information for: " + ", ".join(sorted(unknown)))
    numbers: Dict[str, int] = {}
    lines = ["Third-party software in Papyrus", "===============================", "",
             "Papyrus itself is free software under the GNU Affero General Public License 3.0 (see LICENSE).", "",
             OTHER, "Open data in this copy", "----------------------", *data_lines(), "", "Python packages", "---------------"]
    for name, dist in sorted(packages.items()):
        used = [numbers.setdefault(text, len(numbers) + 1) for text in licence_texts(name, dist)]
        where = f" (text {', '.join(map(str, used))})" if used else ""
        lines.append(f"{dist.metadata['Name']} {dist.version}: {licence_name(dist) or 'see its text'}{where}")
    for text, number in numbers.items():
        lines += ["", "=" * 78, f"Text {number}", "=" * 78, text]
    lines += other_texts()
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(lines) + "\n")
    return packages


def bundled_packages(modules: Iterable[str]) -> Set[str]:
    owners = metadata.packages_distributions()
    owners.pop("backports", None)           # a folder several unrelated packages share
    return {key(dist) for module in modules if module.split(".")[0] not in sys.stdlib_module_names
            for dist in owners.get(module.split(".")[0], ())}


RESTRICTED_NAMES = {"metrics.db": "SCImago ranks and a list of accused journals", "default_english.json": "a dictionary of unknown origin"}
RESTRICTED_TABLES = {"sjr", "predatory_journals"}


def restricted_files(paths: Iterable[str]) -> List[str]:
    """Data that may not be published, by name or by what a database holds."""
    found = []
    for path in paths:
        name = os.path.basename(path).lower()
        if name in RESTRICTED_NAMES or re.search(r"scimago|scimagojr|predatory.*\.(csv|json|db)", name):
            found.append(f"{path} ({RESTRICTED_NAMES.get(name, 'journal ranks or accusations')})")
        elif name.endswith((".db", ".sqlite", ".sqlite3")):
            with closing(sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro&immutable=1", uri=True)) as db:
                tables = {row[0].lower() for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            if tables & RESTRICTED_TABLES:
                found.append(f"{path} (tables {sorted(tables & RESTRICTED_TABLES)})")
    return found


def check_files(paths: Iterable[str]) -> None:
    if found := restricted_files(paths):
        raise SystemExit("Build stopped. These files may not be published: " + "; ".join(found))


def check_bundle(modules: Iterable[str]) -> None:
    """Fail when the build holds a package without a notice, or one that may not be shipped."""
    bundled = bundled_packages(modules)
    forbidden = [f"{name} ({FORBIDDEN[name]})" for name in sorted(bundled & set(FORBIDDEN))
                 if name != "pymupdf-layout" or any(m.startswith("pymupdf.layout") for m in modules)]
    missing = bundled - set(installed_closure(requirement_names())) - ALLOWED_EXTRA - set(FORBIDDEN)
    if forbidden or missing:
        raise SystemExit(f"Build stopped. Must not be shipped: {forbidden or 'none'}. "
                         f"Without a notice: {sorted(missing) or 'none'}. Build in a clean environment.")


if __name__ == "__main__":
    count = len(write(os.devnull if "--check" in sys.argv else OUTPUT))
    print(f"{count} packages, every one with licence information")

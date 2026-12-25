"""A report for bug reports that cannot give the user's work away.

It is built from an allow-list, not by searching for secrets. Log messages can hold document text,
prompts or answers, so a message is copied only when its source is known not to handle any
(``SAFE_TAGS``). Of everything else only the kind is kept: which part spoke, the type of an error
and where in the program it happened. Nothing is sent anywhere; the user reads it and saves it.
"""
from __future__ import annotations

import importlib.metadata
import os
import platform
import re
import sys
from collections import Counter
from typing import Dict, Iterable, List, Mapping

from core.utils import app_paths
from core.version import __version__

PACKAGES = ("PySide6", "PyMuPDF", "chromadb", "onnxruntime", "tokenizers", "faster-whisper", "ctranslate2",
            "fastapi", "duckdb", "pyarrow", "numpy")
SAFE_TAGS = ("Startup", "System", "SelfCheck", "PluginLoader", "UiStallMonitor")
SAFE_ERRORS = ("ImportError", "ModuleNotFoundError", "PermissionError", "FileNotFoundError", "OSError",
               "MemoryError")                       # their messages name files and modules; both are cleaned
LOG_FILES = (("Application log", ("logs", "papyrus.log")), ("Native crashes", ("logs", "native_crash.log")),
             ("Crash log", ("crash.log",)), ("Freezes", ("stall.log",)))
TAIL_BYTES = 200_000
MAX_LINES = 250
MAX_LINE = 240

_FRAME = re.compile(r'^\s*File "([^"]*)", line (\d+)(?:,? in ([\w<>.]+))?')
_TAGGED = re.compile(r"^\[([A-Za-z][A-Za-z0-9 _.-]{0,40})\]\s*(.*)$")
_ERROR = re.compile(r"^\s*((?:[A-Za-z_]\w*\.)*[A-Za-z_]\w*(?:Error|Exception|Warning|Interrupt|Timeout))\s*(?::\s*(.*))?$")
_LEVEL = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\S* (DEBUG|INFO|WARNING|ERROR|CRITICAL) \[([\w.]{1,80})\]")
_FIXED = re.compile(r"^(Traceback \(most recent call last\):|Fatal Python error: [\w ]{1,60}|--- UNHANDLED EXCEPTION ---"
                    r"|(Current thread|Thread) 0x[0-9a-f]+.*\(most recent call first\):)$")
_STAMP = re.compile(r"^\[?\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d[.\d]*\]?$")
_STALL = re.compile(r"^.{0,40}\b(froze|stall\w*)\b.{0,20}?([\d.]+ ?m?s)\b.*$", re.I)

_SCRUB = (
    (re.compile(r"[a-zA-Z][a-zA-Z0-9+.-]*://\S+"), "<address>"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), "<email>"),
    (re.compile(r"\"[^\"]*\"|'[^']*'|“[^”]*”|‘[^’]*’|«[^»]*»"), "<hidden>"),
    (re.compile(r"(?:[A-Za-z]:)?[\\/]+[^\n]*[\\/][^\n]*$"), "<path>"),       # paths may contain spaces: to the end
    (re.compile(r"\b[\w-]*(?:key|token|secret|password)[\w-]*\s*[=:]\s*\S+", re.I), "<secret>"),
    (re.compile(r"\b[A-Za-z0-9_\-]{24,}\b"), "<hidden>"),
)


def scrub(text: str) -> str:
    """Remove addresses, paths, quoted text and anything that looks like a key."""
    for pattern, replacement in _SCRUB:
        text = pattern.sub(replacement, text)
    return text[:MAX_LINE]


def _program_file(path: str) -> str:
    """Where a line of code is, without the folders of this computer."""
    path = path.replace("\\", "/")
    for marker in ("/site-packages/", "/_internal/"):
        if marker in path:
            return path.split(marker, 1)[1]
    root = app_paths.program_dir().replace("\\", "/").rstrip("/") + "/"
    if path.startswith(root):
        return path[len(root):]
    return path.rsplit("/", 1)[-1] if re.search(r"/(lib/)?python3?[\d.]*/", path, re.I) else "<other file>"


def _clean_line(line: str) -> str:
    """The part of a log line that is safe to share, or an empty string."""
    text = line.rstrip()
    frame = _FRAME.match(text)
    if frame:
        return f"  File {_program_file(frame[1])}, line {frame[2]}" + (f", in {frame[3]}" if frame[3] else "")
    if _FIXED.match(text) or _STAMP.match(text):
        return text
    tagged = _TAGGED.match(text)
    if tagged:
        tag, message = tagged.groups()
        if tag in SAFE_TAGS:
            return f"[{tag}] {scrub(message)}"
        error = re.search(r"\b\w+(?:Error|Exception)\b", message)
        return f"[{tag}] (message hidden{': ' + error[0] if error else ''})"
    level = _LEVEL.match(text)
    if level:
        return f"{level[1]} {level[2]} [{level[3]}] (message hidden)"
    error = _ERROR.match(text)
    if error:
        kind, message = error.groups()
        shown = scrub(message or "") if kind.rsplit(".", 1)[-1] in SAFE_ERRORS else "(message hidden)" if message else ""
        return f"{kind}: {shown}" if shown else kind
    stall = _STALL.match(text)
    return f"The interface froze for {stall[2]}" if stall else ""


def clean_log(text: str) -> List[str]:
    lines, hidden = [], 0
    for line in text.splitlines():
        shown = _clean_line(line)
        if shown:
            if hidden:
                lines.append(f"({hidden} lines hidden)")
                hidden = 0
            lines.append(shown)
        elif line.strip():
            hidden += 1
    return (lines + ([f"({hidden} lines hidden)"] if hidden else []))[-MAX_LINES:]


def _tail(path: str) -> str:
    try:
        with open(path, "rb") as handle:
            handle.seek(max(0, os.path.getsize(path) - TAIL_BYTES))
            return handle.read().decode("utf-8", "replace")
    except OSError:
        return ""


def _setting_groups(names: Iterable[str]) -> Dict[str, int]:
    """Setting names only, never values. A name can end in a document's name, so only its group counts."""
    return dict(sorted(Counter(re.split(r"[/:\\]", name, maxsplit=1)[0] for name in names
                               if re.match(r"^[A-Za-z][\w.-]{0,60}(?:[/:\\]|$)", name)).items()))


def _versions() -> List[str]:
    lines = [f"Papyrus {__version__} ({'installed' if app_paths.is_frozen() else 'from source'})",
             f"Python {platform.python_version()}, {platform.architecture()[0]}"]
    for name in PACKAGES:
        try:
            lines.append(f"{name} {importlib.metadata.version(name)}")
        except importlib.metadata.PackageNotFoundError:
            lines.append(f"{name}: no version information")
    return lines


def _computer() -> List[str]:
    lines = [f"System: {platform.system()} {platform.release()} ({platform.version()[:80]}), {platform.machine()}",
             f"Processor cores: {os.cpu_count()}"]
    try:
        import psutil
        memory = psutil.virtual_memory()
        lines.append(f"Memory: {memory.total / 2 ** 30:.1f} GB, {memory.available / 2 ** 30:.1f} GB free")
        lines.append(f"Free disk space: {psutil.disk_usage(app_paths.user_data_dir()).free / 2 ** 30:.0f} GB")
    except (ImportError, OSError):
        lines.append("Memory: unknown")
    lines.append(f"Text encoding: {sys.getfilesystemencoding()}")
    return lines


def build_report(screens: Iterable[str] = (), setting_names: Iterable[str] = (),
                 plugins: Mapping[str, str] = {}, data_dir: str = "") -> str:
    """The whole report as text. ``screens`` are descriptions made by the interface."""
    base = data_dir or app_paths.user_data_dir()
    sections = [
        ("Versions", _versions()), ("Computer", _computer()), ("Screens", list(screens) or ["unknown"]),
        ("Plugins", [f"{name} {version}" for name, version in sorted(plugins.items())] or ["none"]),
        ("Settings in use (names only)", [f"{name} ({count})" for name, count in _setting_groups(setting_names).items()]
         or ["none"]),
    ]
    for title, parts in LOG_FILES:
        sections.append((title, clean_log(_tail(os.path.join(base, *parts))) or ["empty"]))
    body = "\n\n".join(f"== {title} ==\n" + "\n".join(lines) for title, lines in sections)
    return ("Papyrus diagnostics\n\nThis file holds no documents, notes, chats, prompts, keys, file names or folders.\n"
            "Log messages that could hold any of them are shown as \"message hidden\".\n\n" + body + "\n")

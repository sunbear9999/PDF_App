"""Addresses of programs that serve Papyrus on this computer.

``localhost`` is avoided: Windows may try its IPv6 form first and wait about two seconds
before every request.
"""
from __future__ import annotations

import os
import socket
from urllib.parse import urlsplit

LOOPBACK = "127.0.0.1"
OLLAMA_PORT = 11434
_ANY_ADDRESS = {"", "0.0.0.0", "::", "[::]"}


def ollama_base_url() -> str:
    """``http://127.0.0.1:11434``, or the address in Ollama's own ``OLLAMA_HOST`` setting."""
    value = os.environ.get("OLLAMA_HOST", "").strip()
    if not value:
        return f"http://{LOOPBACK}:{OLLAMA_PORT}"
    parts = urlsplit(value if "://" in value else f"http://{value}")
    try:
        port = parts.port
    except ValueError:
        port = None
    host = parts.hostname or ""
    host = LOOPBACK if host in _ANY_ADDRESS else (f"[{host}]" if ":" in host else host)
    default = 443 if parts.scheme == "https" else OLLAMA_PORT
    return f"{parts.scheme}://{host}:{port or default}"


def free_port(preferred: int) -> int:
    """``preferred`` when nothing listens there, else a free port chosen by the system."""
    for port in (preferred, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            if os.name == "nt":            # otherwise Windows lets two programs share a port
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            else:
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind((LOOPBACK, port))
                return probe.getsockname()[1]
            except OSError:
                continue
    return preferred

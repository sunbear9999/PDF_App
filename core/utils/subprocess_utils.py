"""The one way Papyrus starts other programs.

On Windows a console program started by a windowed app opens a black window; these helpers
hide it. In a packaged app they also stop the bundle's own library path from leaking into
the child, and can tie a server to Papyrus so it does not outlive a crash.
"""
from __future__ import annotations

import os
import subprocess
import sys
from typing import Optional

DEFAULT_TIMEOUT_S = 60
PIPE, DEVNULL, STDOUT = subprocess.PIPE, subprocess.DEVNULL, subprocess.STDOUT
CalledProcessError, TimeoutExpired = subprocess.CalledProcessError, subprocess.TimeoutExpired
SubprocessError, Popen = subprocess.SubprocessError, subprocess.Popen

_job_handle = None


def _prepare(kwargs: dict) -> dict:
    if sys.platform == "win32":
        kwargs["creationflags"] = kwargs.get("creationflags", 0) | subprocess.CREATE_NO_WINDOW
    elif getattr(sys, "frozen", False):
        env = dict(kwargs.get("env") or os.environ)
        original = env.pop("LD_LIBRARY_PATH_ORIG", None)
        env.pop("LD_LIBRARY_PATH", None)
        if original:
            env["LD_LIBRARY_PATH"] = original
        kwargs["env"] = env
    if kwargs.get("text") and "encoding" not in kwargs:
        kwargs.update(encoding="utf-8", errors="replace")
    return kwargs


def run(cmd, *, timeout: Optional[float] = DEFAULT_TIMEOUT_S, **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, timeout=timeout, **_prepare(kwargs))


def check_output(cmd, *, timeout: Optional[float] = DEFAULT_TIMEOUT_S, **kwargs):
    return subprocess.check_output(cmd, timeout=timeout, **_prepare(kwargs))


def popen(cmd, *, ends_with_app: bool = False, **kwargs) -> subprocess.Popen:
    """``ends_with_app``: Windows closes the child when Papyrus ends, even after a crash."""
    process = subprocess.Popen(cmd, **_prepare(kwargs))
    if ends_with_app and sys.platform == "win32":
        _tie_to_app(process)
    return process


def can_install_python_packages() -> bool:
    """False in a packaged app: ``sys.executable`` is Papyrus there, not Python."""
    return not getattr(sys, "frozen", False)


def _tie_to_app(process) -> None:
    """Put the child in a Job Object that Windows closes together with this process."""
    global _job_handle
    try:
        import ctypes
        from ctypes import wintypes

        class BasicLimits(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class ExtendedLimits(ctypes.Structure):
            _fields_ = [("Basic", BasicLimits), ("IoInfo", ctypes.c_uint64 * 6),
                        ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                        ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateJobObjectW.restype = wintypes.HANDLE
        kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        if _job_handle is None:
            handle = kernel.CreateJobObjectW(None, None)
            limits = ExtendedLimits()
            limits.Basic.LimitFlags = 0x2000                       # KILL_ON_JOB_CLOSE
            if not handle or not kernel.SetInformationJobObject(
                    handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)):   # 9 = extended limits
                return
            _job_handle = handle
        kernel.AssignProcessToJobObject(_job_handle, int(process._handle))
    except Exception as exc:      # the server still runs; it is stopped on a normal exit
        print(f"[Process] Could not tie the child process to Papyrus: {exc}")

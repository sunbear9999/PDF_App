"""The one way Papyrus starts other programs.

On Windows a console program started by a windowed app opens a black window; these helpers
hide it. In a packaged app they also stop the bundle's own library path from leaking into
the child, and can tie a server to Papyrus so it does not outlive a crash.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from typing import Callable, List, Optional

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


STOP_WAIT_S = 3
POLL_S = 0.1


@dataclass
class CommandResult:
    returncode: Optional[int] = None
    output: str = ""
    cancelled: bool = False
    timed_out: bool = False
    # Programs that could not be stopped, e.g. an installer running as administrator.
    still_running: List[int] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not (self.cancelled or self.timed_out)


def run_cancellable(cmd, *, cancelled: Callable[[], bool], timeout: Optional[float] = None, **kwargs) -> CommandResult:
    """Run a program, stopping it and everything it started when cancelled or out of time."""
    started, result = time.monotonic(), CommandResult()
    with tempfile.TemporaryFile(mode="w+t", encoding="utf-8", errors="replace") as output:
        process = popen(cmd, stdout=output, stderr=STDOUT, stdin=DEVNULL, **kwargs)
        while process.poll() is None:
            result.cancelled = cancelled()
            result.timed_out = timeout is not None and time.monotonic() - started > timeout
            if result.cancelled or result.timed_out:
                result.still_running = stop_tree(process)
                break
            time.sleep(POLL_S)
        output.seek(0)
        result.output, result.returncode = output.read().strip(), process.poll()
    return result


def stop_tree(process: subprocess.Popen) -> List[int]:
    """Stop a program and its children. Returns the ones this user is not allowed to stop."""
    import psutil
    try:
        root = psutil.Process(process.pid)
        family = [*root.children(recursive=True), root]
    except psutil.NoSuchProcess:
        return []
    for step, wait in (("terminate", STOP_WAIT_S), ("kill", 1)):
        for member in family:
            try:
                getattr(member, step)()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        family = psutil.wait_procs(family, timeout=wait)[1]
        if not family:
            break
    return [member.pid for member in family]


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

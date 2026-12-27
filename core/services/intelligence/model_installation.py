"""Cancellable package installation for catalog-driven model installers."""
from core.utils import subprocess_utils as subprocess
import sys
import importlib.util
import shutil

from core.services.document.ocr_engine_setup import install_command, manual_install_hint, tesseract_path

PACKAGED_APP_MESSAGE = "This option needs a Python installation and is not available in the installed version of Papyrus."


def run_package_command(cmd, log, cancelled=None):
    cancelled = cancelled or (lambda: False)
    if cancelled():
        return {"ok": False, "cancelled": True, "error": "Cancelled"}
    if cmd[0] == sys.executable and not subprocess.can_install_python_packages():
        # In a packaged app this would start a second Papyrus instead of Python.
        return {"ok": False, "error": PACKAGED_APP_MESSAGE}
    log("$ " + " ".join(cmd))
    result = subprocess.run_cancellable(cmd, cancelled=cancelled)
    if result.output:
        log(result.output)
    if result.still_running:
        return {"ok": False, "cancelled": True, "still_running": result.still_running,
                "error": "Papyrus stopped waiting, but the installer is still open. Finish or close it there."}
    if result.cancelled:
        return {"ok": False, "cancelled": True, "error": "Cancelled"}
    return {"ok": result.ok, "error": "" if result.ok else result.output or f"The installer ended with code {result.returncode}."}


def ensure_runtimes(spec, log, cancelled):
    modules = [*spec.runtime_modules, *getattr(spec, "install_modules", [])]
    missing = [module for module in modules if importlib.util.find_spec(module) is None]
    if not missing:
        return {"ok": True}
    return run_package_command([sys.executable, "-m", "pip", "install", *missing], log, cancelled)


def system_status(spec):
    """``ready`` when the OS program is on PATH (Tesseract today)."""
    if spec.system_binary == "tesseract":
        return "ready" if tesseract_path() else "missing"
    return "ready" if shutil.which(spec.system_binary) else "missing"


def system_installable(spec):
    if spec.system_binary != "tesseract":
        return False
    return install_command() is not None


def install_system_dependency(spec, log, cancelled):
    cmd = install_command() if spec.system_binary == "tesseract" else None
    if not cmd:
        return {"ok": False, "error": "No supported package manager was found. " + manual_install_hint()}
    log("Your system will ask for permission to install software.")
    result = run_package_command(cmd, log, cancelled)
    if result.get("cancelled"):
        return result
    if not result.get("ok"):
        error = result.get("error") or ""
        # pkexec exits 126/127 when the password prompt is dismissed or denied.
        if "dismissed" in error.lower() or "not authorized" in error.lower() or "code 126" in error:
            error = "Installation was not authorised. " + manual_install_hint()
        return {"ok": False, "error": error}
    if system_status(spec) != "ready":
        return {"ok": False, "error": "The installer finished but the program was not found. "
                + manual_install_hint()}
    return {"ok": True}


def perform_operation(service, dep_id, action, source_dir, **kwargs):
    if action == "install":
        return service.install(dep_id, **kwargs)
    if not service._install_lock.acquire(blocking=False):
        return {"ok": False, "error": "Another model operation is in progress."}
    try:
        if action == "import":
            result = service.import_model_folder(dep_id, source_dir)
        elif action == "validate":
            result = service.validate(dep_id)
        else:
            raise ValueError("Unknown model operation.")
        service._operation_errors[dep_id] = str(result.get("error") or "")
        return result
    finally:
        service._install_lock.release()

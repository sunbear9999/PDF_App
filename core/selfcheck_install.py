"""Self-check: can this build install a model, cancel, and replace one?

It uses the real install queue, downloader, validator and folder swap on a model of about 1 MB,
which a web server on this computer provides. Nothing is downloaded from the internet.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Any, Callable

CANCEL_SECONDS = 2.0            # what AI Setup promises
WAIT_SECONDS = 30.0
MODEL, OTHER = "check_model", "check_other"
TOKENS = 64


def install_check(folder: str) -> str:
    from core.selfcheck_server import FileServer
    from core.services.intelligence import model_download
    server, host = FileServer(), model_download.HOST
    model_download.HOST = server.add("", b"").rstrip("/")
    trial = None
    try:
        trial = _Trial(Path(folder, "Modelle ü"), server)
        steps = (trial.interrupted_then_continued, trial.cancelled_then_next, trial.bad_files_keep_the_old_model,
                 trial.replaced_while_in_use, trial.program_stopped)
        return "; ".join(step() for step in steps)
    finally:
        if trial is not None:
            trial.queue.shutdown()
        server.close()
        model_download.HOST = host


class _Trial:
    def __init__(self, root: Path, server: Any) -> None:
        from core.services.intelligence.model_dependency_service import ModelDependencyService
        from core.services.system.install_manager import InstallManager
        self.server, self.queue = server, InstallManager()
        self.models = ModelDependencyService(str(root))
        self.models._specs = []
        self.offer(MODEL, 1.0)
        self.offer(OTHER, 1.0)

    # ------------------------------------------------------------- the steps

    def interrupted_then_continued(self) -> str:
        """The line drops halfway and the server refuses the next tries."""
        self.server.plan[_address(MODEL)] = ["cut", *["busy"] * 3]
        self.submit(MODEL)
        until(lambda: len(self.requests(MODEL)) >= 2)
        self.queue.cancel(MODEL)
        until(lambda: not self.queue.busy())
        expect(self.models.status(MODEL) == "missing", "an unfinished model counts as installed")
        self.server.plan[_address(MODEL)] = []
        self.finish(MODEL)
        expect(any(asked.startswith("bytes=") and asked != "bytes=0-" for asked in self.requests(MODEL)),
               "the download did not continue where it stopped")
        self.works(MODEL, 1.0)
        return "installed after an interruption"

    def cancelled_then_next(self) -> str:
        """What went wrong on Windows: one stalled download could not be cancelled and blocked the others."""
        self.offer(MODEL, 2.0, "stall")
        self.submit(MODEL)
        self.submit(OTHER)
        until(lambda: self.requests(MODEL)[-1:] and not self.server.plan[_address(MODEL)])
        began = time.monotonic()
        self.queue.cancel(MODEL)
        until(lambda: not self.queue.job(MODEL).active)
        took = time.monotonic() - began
        expect(self.queue.job(MODEL).state.value == "cancelled", "the job was not cancelled")
        expect(took <= CANCEL_SECONDS, f"cancelling took {took:.1f} seconds")
        until(lambda: not self.queue.busy())
        expect(self.queue.job(OTHER).state.value == "done", f"the next one failed: {self.queue.job(OTHER).error}")
        self.works(MODEL, 1.0)
        return f"cancelled in {took:.1f} s and the next one ran"

    def bad_files_keep_the_old_model(self) -> str:
        self.offer(MODEL, 2.0, published=b"x" * len(_model(2.0)))
        self.fails(MODEL, "a file with the wrong checksum was accepted")
        self.offer(MODEL, 2.0, model=b"not a model" * 9000)
        self.fails(MODEL, "a model that does not run was accepted")
        self.works(MODEL, 1.0)
        return "bad files refused and the old model kept"

    def replaced_while_in_use(self) -> str:
        """Windows cannot replace an open file, so Papyrus must let go of the model first."""
        opened = [open(self.folder(MODEL) / "model.onnx", "rb")]
        self.offer(MODEL, 3.0)
        try:
            job = self.submit(MODEL)            # nothing closes the file: refused on Windows, allowed elsewhere
            until(lambda: not self.queue.busy())
            replaced = job.state.value == "done"
            self.works(MODEL, 3.0 if replaced else 1.0)
            self.models.register_reload_callback(MODEL, lambda: opened and opened.pop().close())
            self.offer(MODEL, 4.0)
            self.finish(MODEL)
        finally:
            while opened:
                opened.pop().close()
        self.works(MODEL, 4.0)
        return "replaced while in use" + ("" if replaced else " (refused while another program held the file)")

    def program_stopped(self) -> str:
        """Installers of other programs run as processes: cancelling ends them."""
        from core.services.intelligence.model_installation import run_package_command
        waiting = ["ping", "-n", "60", "127.0.0.1"] if sys.platform == "win32" else ["sleep", "60"]
        began = time.monotonic()
        result = run_package_command(waiting, lambda _text: None, lambda: time.monotonic() - began > 0.5)
        took = time.monotonic() - began
        expect(result.get("cancelled") and not result.get("still_running"), "a running program was not stopped")
        expect(took < 10, f"stopping a program took {took:.0f} seconds")
        return "running program stopped"

    # ------------------------------------------------------------- tools

    def offer(self, name: str, answer: float, *plan: str, model: bytes = b"", published: bytes = b"") -> None:
        """Publish a version of the model that always answers ``answer``."""
        from hashlib import sha256
        from core.models.model_dependency_models import ModelDependencySpec
        files = {"model.onnx": model or _model(answer), "tokenizer.json": _tokenizer()}
        for path, data in files.items():
            self.server.add(f"{name}/files/resolve/v1/{path}", published or data if path == "model.onnx" else data,
                            *(plan if path == "model.onnx" else ()))
        self.models._specs = [spec for spec in self.models._specs if spec.id != name] + [ModelDependencySpec(
            id=name, label=name, description="", kind="onnx_hf", hf_repo=f"{name}/files", hf_revision="v1",
            hf_files={path: [path] for path in files}, dest_dir=self.models._model_dir(name),
            file_sha256={path: sha256(data).hexdigest() for path, data in files.items()},
            file_sizes={path: len(data) for path, data in files.items()})]

    def submit(self, name: str) -> Any:
        return self.queue.submit(name, name, lambda report: self.models.install(
            name, log=report.log, cancel_check=report.cancelled))

    def finish(self, name: str) -> None:
        job = self.submit(name)
        until(lambda: not self.queue.busy())
        expect(job.state.value == "done", f"the installation failed: {job.details}")

    def fails(self, name: str, otherwise: str) -> None:
        job = self.submit(name)
        until(lambda: not self.queue.busy())
        expect(job.state.value == "failed" and bool(job.error), otherwise)

    def works(self, name: str, answer: float) -> None:
        """The installed model is complete, is the expected version, and nothing half finished lies beside it."""
        import numpy as np
        import onnxruntime
        expect(self.models.status(name) == "ready", f"the model is {self.models.status(name)}, not ready")
        session = onnxruntime.InferenceSession((self.folder(name) / "model.onnx").read_bytes(),
                                               providers=["CPUExecutionProvider"])
        found = float(session.run(None, {"input_ids": np.ones((1, 3), dtype=np.int64)})[0][0][0])
        expect(found == answer, f"the installed model is version {found}, not {answer}")
        left = [path.name for path in Path(self.models.models_root).iterdir()
                if path.name.startswith(".") and path.name != ".downloads"]
        expect(not left, f"left behind: {left}")

    def folder(self, name: str) -> Path:
        return Path(self.models.get(name).dest_dir)

    def requests(self, name: str) -> list[str]:
        """The ``Range`` header of each request for the model file."""
        return [asked for path, asked in self.server.requests if path == _address(name)]


def _address(name: str) -> str:
    return f"/{name}/files/resolve/v1/model.onnx"


def _model(answer: float) -> bytes:
    """A model that looks up 1 MB of numbers and answers with the same number for every text."""
    import numpy as np
    from onnx import TensorProto, helper, numpy_helper
    table = np.full((TOKENS, 4096), answer, dtype=np.float32)
    graph = helper.make_graph(
        [helper.make_node("Gather", ["table", "input_ids"], ["found"]),
         helper.make_node("ReduceMean", ["found"], ["scores"], axes=[1], keepdims=0)], "check",
        [helper.make_tensor_value_info("input_ids", TensorProto.INT64, [None, None])],
        [helper.make_tensor_value_info("scores", TensorProto.FLOAT, [None, 4096])],
        [numpy_helper.from_array(table, "table")])
    return helper.make_model(graph, opset_imports=[helper.make_opsetid("", 17)], ir_version=9).SerializeToString()


def _tokenizer() -> bytes:
    from tokenizers import Tokenizer, models, pre_tokenizers
    tokenizer = Tokenizer(models.WordLevel({"[UNK]": 0, "Papyrus": 1}, unk_token="[UNK]"))
    tokenizer.pre_tokenizer = pre_tokenizers.Whitespace()
    return tokenizer.to_str().encode("utf-8")


def expect(condition: Any, problem: str) -> None:
    if not condition:
        raise RuntimeError(problem)


def until(ready: Callable[[], Any], seconds: float = WAIT_SECONDS) -> None:
    """Keep Qt running until ``ready``; the queue reports through signals."""
    from PySide6.QtCore import QCoreApplication
    ends = time.monotonic() + seconds
    while not ready():
        if time.monotonic() > ends:
            raise RuntimeError(f"nothing happened for {seconds:.0f} seconds")
        QCoreApplication.processEvents()
        time.sleep(0.005)

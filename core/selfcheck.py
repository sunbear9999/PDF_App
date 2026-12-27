"""``Papyrus --self-check [report] [example folder]``: does this build have and do everything it needs?

Used by the Windows build and by testers. It reads and writes only a temporary folder and
reports each part separately, so one failure does not hide the next. With an example folder it also
opens that built example project, to prove that one made on another system works here.
"""
from __future__ import annotations

import json
import os
import platform
import sys
import tempfile
import time
import traceback
from typing import Callable, Dict

from core.utils import app_paths
from core.version import __version__

REQUIRED_FILES = (
    ("icon.png",), ("assets", "quill", "quill.js"), ("assets", "quill", "LICENSE.txt"),
    ("assets", "dictionary", "english.json"), ("assets", "dictionary", "LICENSE.txt"), ("assets", "journal_data", "README.txt"),
    ("assets", "opendeck", "index.html"), ("assets", "opendeck", "MODIFICATIONS.md"), ("assets", "opendeck", "vendor", "fonts", "fonts.css"), ("assets", "fonts", "inter", "Inter-Regular.ttf"),
    ("assets", "icons", "lucide", "LICENSE"), ("core", "analysis_templates.json"),
    ("assets", "methodology", "manifest.json"), ("assets", "methodology", "meaning_index.npz"),
    ("core", "help", "content", "topics", "1_getting_started.yaml"), ("core", "help", "content", "synonyms.json"),
    ("core", "help", "content", "walkthroughs", "research_walkthrough.yaml"), ("assets", "example_project", "README.md"), ("web", "frontend", "dist", "index.html"),
    ("plugins", "zotero", "plugin.py"),
)


def _bundled_files() -> str:
    missing = ["/".join(parts) for parts in REQUIRED_FILES if not os.path.isfile(app_paths.resource(*parts))]
    if missing:
        raise FileNotFoundError(", ".join(missing))
    return f"{len(REQUIRED_FILES)} files"


def _qt_window() -> str:
    from PySide6.QtSvg import QSvgRenderer
    from PySide6.QtWidgets import QLabel
    label = QLabel("Papyrus")
    label.show()
    folder = app_paths.resource("assets", "icons", "lucide")
    icon = next(name for name in sorted(os.listdir(folder)) if name.endswith(".svg"))
    if not QSvgRenderer(os.path.join(folder, icon)).isValid():
        raise RuntimeError("SVG icons cannot be drawn")
    label.close()
    return "window and icons"


def _web_engine() -> str:
    from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, QTimer
    from PySide6.QtWebEngineWidgets import QWebEngineView
    view, loop, result = QWebEngineView(), QEventLoop(), []
    view.loadFinished.connect(lambda ok: (result.append(ok), loop.quit()))
    view.setHtml("<p>Papyrus</p>")
    QTimer.singleShot(30000, loop.quit)
    loop.exec()
    view.deleteLater()                    # the page must go before Qt shuts its web profile down
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    if result != [True]:
        raise RuntimeError("the embedded web page did not load")
    return "page loaded"


def _multimedia() -> str:
    from PySide6.QtMultimedia import QMediaFormat
    formats = QMediaFormat().supportedFileFormats(QMediaFormat.ConversionMode.Decode)
    return f"{len(formats)} media formats"


def _onnx() -> str:
    import numpy as np
    import onnx
    import onnxruntime
    from onnx import TensorProto, helper
    node = helper.make_node("Identity", ["x"], ["y"])
    value = lambda name: helper.make_tensor_value_info(name, TensorProto.FLOAT, [1])  # noqa: E731
    model = helper.make_model(helper.make_graph([node], "check", [value("x")], [value("y")]),
                              opset_imports=[helper.make_opsetid("", 17)], ir_version=9)
    onnx.checker.check_model(model)
    session = onnxruntime.InferenceSession(model.SerializeToString(), providers=["CPUExecutionProvider"])
    if session.run(None, {"x": np.ones(1, dtype=np.float32)})[0][0] != 1:
        raise RuntimeError("wrong result")
    return f"onnxruntime {onnxruntime.__version__}"


def _model_conversion(folder: str) -> str:
    """The step that prepares GLiNER after its download, on a tiny model."""
    from pathlib import Path
    import numpy as np
    import onnx
    import onnxruntime
    from onnx import TensorProto, helper, numpy_helper
    from core.services.intelligence.model_transforms import TRANSFORMS
    staging = Path(folder) / "conversion"
    staging.mkdir()
    table = np.random.default_rng(0).random((64, 32), dtype=np.float32)
    graph = helper.make_graph(
        [helper.make_node("Gather", ["table", "ids"], ["out"])], "check",
        [helper.make_tensor_value_info("ids", TensorProto.INT64, [None])],
        [helper.make_tensor_value_info("out", TensorProto.FLOAT, [None, 32])],
        [numpy_helper.from_array(table, "table")])
    onnx.save(helper.make_model(graph, opset_imports=[helper.make_opsetid("", 17)], ir_version=9),
              str(staging / "model.onnx"))
    result = TRANSFORMS["quantize_embeddings"](staging, lambda _message: None)
    session = onnxruntime.InferenceSession(str(staging / "model.onnx"), providers=["CPUExecutionProvider"])
    out = session.run(None, {"ids": np.array([3, 7], dtype=np.int64)})[0]
    if not result["ok"] or np.abs(out - table[[3, 7]]).max() > 0.01:
        raise RuntimeError("the converted model gives different numbers")
    return "converted and compared"


def _vector_store(folder: str) -> str:
    import chromadb
    from chromadb.config import Settings
    client = chromadb.PersistentClient(path=os.path.join(folder, "vectors"),
                                       settings=Settings(anonymized_telemetry=False))
    collection = client.create_collection("check")
    collection.add(ids=["a", "b"], embeddings=[[1.0, 0.0], [0.0, 1.0]], documents=["one", "two"])
    if collection.query(query_embeddings=[[1.0, 0.1]], n_results=1)["ids"] != [["a"]]:
        raise RuntimeError("wrong search result")
    return f"chromadb {chromadb.__version__}"


def _documents(folder: str) -> str:
    import fitz
    path = os.path.join(folder, "Prüfung ü.pdf")
    doc = fitz.open()
    doc.new_page().insert_text((72, 72), "Papyrus self check")
    doc.save(path)
    doc.close()
    with fitz.open(path) as again:
        if "self check" not in again[0].get_text():
            raise RuntimeError("text was not read back")
    return f"PyMuPDF {fitz.VersionBind}"


def _project(folder: str) -> str:
    from core.project_manager import ProjectManager
    path = os.path.join(folder, "Prüfprojekt ü.pdfproj")
    first = ProjectManager()
    if not first.create_project(path):
        raise RuntimeError(first.last_error)
    first.set_metadata("check", "ok")
    first._conn.close()
    second = ProjectManager()
    if not second.load_project(path) or second.get_metadata("check") != "ok":
        raise RuntimeError(second.last_error or "saved data was not read back")
    second._conn.close()
    return "created, closed and reopened"


def _speech() -> str:
    import ctranslate2
    import faster_whisper
    vad = os.path.join(os.path.dirname(faster_whisper.__file__), "assets")
    if not os.path.isdir(vad) or not os.listdir(vad):
        raise FileNotFoundError("faster_whisper/assets")
    return f"ctranslate2 {ctranslate2.__version__}"


def _journal_data() -> str:
    """The three data files answer, and answer without a network."""
    import socket
    from core.evaluation import journal_data
    from core.evaluation.source_checks import NOTICES_ID
    from core.evaluation.offline_source_evaluator import OfflineSourceEvaluator
    connect = socket.socket.connect

    def refuse(*_args):
        raise RuntimeError("journal data asked for the network")
    socket.socket.connect = refuse
    try:
        data = journal_data.JournalData(app_paths.resource("assets", journal_data.FOLDER))
        counts = [f"{journal_data.NAMES[kind]} {int(data.info(kind).get('row_count', 0)):,}" for kind in journal_data.FILES]
        if data.problems:
            raise RuntimeError(str(data.problems))
        result = OfflineSourceEvaluator(data).run_scoring(
            "none.pdf", "https://doi.org/10.1016/S0140-6736(97)11096-0", "PLOS ONE", True, True, [], ["1932-6203"])
        found = {row.metric_id: row.status for row in result.ledger}
        if not result.is_retracted or (found["journal"], found["doaj"], found[NOTICES_ID]) != ("found", "found", "retracted"):
            raise RuntimeError(f"wrong answers: {found}")
    finally:
        socket.socket.connect = connect
    return "; ".join(counts)


def _example_project(folder: str = "") -> str:
    """Absent is fine; one that users can open must be complete. ``folder``: check this one, which must be there."""
    from pathlib import Path
    from core.services.example_project import validator
    from core.services.example_project.bundle import ExampleError, read_bundle
    try:
        bundle = read_bundle(Path(folder) if folder else None)
    except ExampleError as exc:
        if folder:
            raise
        return str(exc)
    report = validator.validate(bundle.folder)
    if report.problems:
        raise RuntimeError("; ".join(report.problems))
    return "; ".join([f"{bundle.title} {bundle.version}", *report.facts])


def _dictionary(folder: str) -> str:
    from core.dictionary_manager import DictionaryManager
    manager = DictionaryManager(os.path.join(folder, "words"))
    count = manager.install_default(app_paths.resource("assets", "dictionary", "english.json"), "English")
    if not manager.exact_search("argument"):
        raise RuntimeError("a common word was not found")
    manager._conn.close()
    return f"{count:,} entries"


def _slides(folder: str) -> str:
    """OpenDeck loads its own fonts and icons, keeps data, and asks no other computer for anything."""
    import importlib
    return importlib.import_module("gui.docks.opendeck_web").self_check(os.path.join(folder, "slides"))


def _web_companion() -> str:
    import uvicorn
    from fastapi import FastAPI
    uvicorn.Config(FastAPI(), log_level="warning", use_colors=False)
    return f"uvicorn {uvicorn.__version__}"


def _app_modules() -> str:
    import importlib
    for name in ("core.papyrus_core", "gui.main_window", "web.server.app"):
        importlib.import_module(name)
    return "application code"


def _plugin_modules() -> str:
    from core.plugins.plugin_loader import _discover_plugins
    from core.plugins.plugin_folders import BUNDLED, folders_in, plugin_folders
    found, expected = _discover_plugins(), plugin_folders()
    inside = set(folders_in(app_paths.bundled_plugins_dir()))
    if getattr(sys, "frozen", False) and inside != set(BUNDLED):
        raise RuntimeError(f"the program contains {sorted(inside)}, not only {sorted(BUNDLED)}")
    if len(found) < len(expected):
        raise RuntimeError(f"loaded {sorted(found)} of {sorted(expected)}")
    return ", ".join(sorted(found))


def _learning() -> str:
    from core.selfcheck_learning import learning_check
    return learning_check()


def _installing(folder: str) -> str:
    from core.selfcheck_install import install_check
    return install_check(folder)


def run_self_check(output_path: str = "", example_folder: str = "") -> int:
    """Run every check, write the report as JSON and return 0 only if all passed."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app = QApplication.instance() or QApplication(sys.argv[:1])
    results: Dict[str, dict] = {}
    with tempfile.TemporaryDirectory(prefix="papyrus-check-", ignore_cleanup_errors=True) as folder:
        os.environ[app_paths.DATA_DIR_ENV] = os.path.join(folder, "data")
        checks: Dict[str, Callable[[], str]] = {
            "files": _bundled_files, "qt": _qt_window, "onnx": _onnx,
            "model_conversion": lambda: _model_conversion(folder),
            "vector_store": lambda: _vector_store(folder), "documents": lambda: _documents(folder),
            "project": lambda: _project(folder), "multimedia": _multimedia, "speech": _speech,
            "web_companion": _web_companion, "application": _app_modules, "plugins": _plugin_modules,
            "example_project": _example_project, "journal_data": _journal_data, "dictionary": lambda: _dictionary(folder),
            "web_engine": _web_engine, "slides": lambda: _slides(folder),
            "learning": _learning, "installing": lambda: _installing(folder),
        }
        if example_folder:
            checks["given_example"] = lambda: _example_project(example_folder)
        for name, check in checks.items():
            started = time.monotonic()
            try:
                results[name] = {"ok": True, "detail": check()}
            except Exception as exc:
                results[name] = {"ok": False, "detail": f"{type(exc).__name__}: {exc}",
                                 "trace": traceback.format_exc()}
            results[name]["seconds"] = round(time.monotonic() - started, 2)
            print(f"[SelfCheck] {'ok  ' if results[name]['ok'] else 'FAIL'} {name}: {results[name]['detail']}")
    passed = all(result["ok"] for result in results.values())
    report = {"version": __version__, "system": platform.platform(), "packaged": app_paths.is_frozen(),
              "passed": passed, "checks": results}
    if output_path:
        with open(output_path, "w", encoding="utf-8") as stream:
            json.dump(report, stream, indent=2, ensure_ascii=False)
    del app
    return 0 if passed else 1

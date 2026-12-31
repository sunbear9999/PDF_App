"""Opens the bundled example project: resume the user's copy, make another, or start over.

Copying happens off the Qt thread; opening goes through ``ProjectIntent.LOAD`` like any project.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Optional

from PySide6.QtCore import QObject, Signal

from core.events.domains.project_events import ProjectIntent, ProjectPayload
from core.services._shared.qt_tasks import MainThreadCaller, SerialTaskQueue
from core.services.example_project import files, objects, working_copy
from core.services.example_project.bundle import MARK_KEY, ExampleBundle, ExampleError, object_names, read_bundle
from core.services.notifications import OPEN_AI_SETUP, NotificationAction, notify
from core.utils.file_ops import FileInUseError

FOLDER = "example_projects"
PREPARED_KEY = "example_project.prepared"
SEARCH = "search.meaning"
PREPARED = ("These results were prepared in advance, on another computer. You can read all of them now. "
            "Processing your own documents starts with the documents you add.")


class ExampleProjectService(QObject):
    changed = Signal()                      # opened, closed, or busy with a copy

    def __init__(self, project_manager: Any, bus: Any, user_data_dir: str, llm_manager: Any = None,
                 folder: Optional[Path] = None, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._pm, self._bus, self._llm = project_manager, bus, llm_manager
        self.root = Path(user_data_dir, FOLDER)
        self.capability_service: Any = None         # set by PapyrusCore once it exists
        self.busy = False
        self._mark: Optional[dict[str, Any]] = None
        self._tasks, self._ui = SerialTaskQueue(self), MainThreadCaller(self)
        self.bundle: Optional[ExampleBundle] = None
        self.unavailable = ""                       # why there is no example, in the user's words
        try:
            self.bundle = read_bundle(folder)
        except ExampleError as exc:
            self.unavailable = str(exc)
        self._objects = object_names(self.bundle.folder) if self.bundle else {}
        bus.project_loaded.connect(self._project_opened)
        bus.project_clearing_started.connect(self._project_closing)

    # ------------------------------------------------------------- state

    @property
    def available(self) -> bool:
        return self.bundle is not None

    def is_open(self) -> bool:
        """The open project is a copy of the example."""
        return self._mark is not None

    def last_copy(self) -> Optional[Path]:
        """The copy the user worked in last."""
        found = working_copy.copies(self.root, self._open_file())
        return found[0] if found else None

    def open_copy(self) -> Optional[Path]:
        """The copy that is open now."""
        return self._open_file() if self.is_open() else None

    def copies(self) -> list[Path]:
        """Every copy, kept ones included, the last used first."""
        return working_copy.copies(self.root, self._open_file())

    def _open_file(self) -> Optional[Path]:
        return Path(self._pm.project_filepath) if self._pm.project_filepath else None

    def _project_opened(self, *_args) -> None:
        self._mark = files.read_mark(self._pm.get_metadata(MARK_KEY, "") or "")
        self.changed.emit()
        if self._mark is not None:
            self._explain()

    def _project_closing(self, *_args) -> None:
        if self._mark is not None:
            self._mark = None
            self.changed.emit()

    # ------------------------------------------------------------- opening

    def open(self, then: Optional[Callable[[], None]] = None) -> None:
        """Resume the last copy, or make the first one. ``then`` runs once the example is open."""
        if self.is_open():
            if then is not None:
                then()
            return
        last = self.last_copy()
        if last is not None:
            self._load(last, then)
        else:
            self.open_new(then)

    def open_this(self, copy: Path) -> None:
        """Return to one particular copy."""
        if self.open_copy() != copy:
            self._load(copy, None)

    def open_new(self, then: Optional[Callable[[], None]] = None) -> None:
        """Another fresh copy; earlier ones stay."""
        self._copy(lambda path: self._load(path, then))

    def reset(self, then: Optional[Callable[[], None]] = None) -> None:
        """Start over. The new copy is made and opened first; the old one is then renamed and kept."""
        old = self._open_file() if self.is_open() else self.last_copy()

        def opened(path: Path) -> None:
            if self._load(path, then) and old is not None:
                self._tasks.submit(lambda: self._keep(old))
        self._copy(opened)

    def _copy(self, done: Callable[[Path], None]) -> None:
        if self.bundle is None or self.busy:
            return
        self._set_busy(True)
        notify("Preparing your copy of the example project…", "info", key="example_project.preparing")

        def work() -> None:
            try:
                path = working_copy.make_copy(self.bundle, self.root)
            except Exception as exc:                # whatever it was, the buttons must work again
                self._ui.call(lambda message=str(exc): self._failed(message))
            else:
                self._ui.call(lambda: self._copied(path, done))
        self._tasks.submit(work)

    def _copied(self, path: Path, done: Callable[[Path], None]) -> None:
        self._set_busy(False)
        done(path)

    def _failed(self, message: str) -> None:
        self._set_busy(False)
        notify(message, "error", title="The example project was not opened")

    def _load(self, path: Path, then: Optional[Callable[[], None]]) -> bool:
        self._bus.project_action_requested.emit(ProjectIntent.LOAD, ProjectPayload(path=str(path)))
        opened = self._open_file() == path          # otherwise ProjectAppService has said why
        if opened and then is not None:
            then()
        return opened

    @staticmethod
    def _keep(old: Path) -> None:
        try:
            kept = working_copy.set_aside(old)
        except (FileInUseError, OSError, ExampleError) as exc:
            notify(f"Your earlier copy stays where it is: {old.parent} ({exc})", "warning", title="A fresh example is open")
            return
        notify(f"Your earlier copy, with everything you did in it, was kept in {kept}", "success",
               title="A fresh example is open")

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        self.changed.emit()

    # ------------------------------------------------------------- honest about where results come from

    def _explain(self) -> None:
        missing = self.search_note()
        notify(f"{PREPARED} {missing}".strip(), "info", title="Example project", key=PREPARED_KEY, can_silence=True,
               action=NotificationAction("Open AI Setup", OPEN_AI_SETUP) if missing else None)

    def search_note(self) -> str:
        """What a new search by meaning needs here, or "" when it works or cannot be told."""
        needed = self.bundle.embedding_model if self.bundle is not None else ""
        if not needed:
            return ""
        if self.capability_service is not None and not self.capability_service.available(SEARCH):
            return f"New searches by meaning need an embedding model; this project was indexed with {needed}."
        from core.llm_manager import _model_key
        active = getattr(self._llm, "_embedding_model_name", lambda: "")()
        if active and _model_key(active) != _model_key(needed):
            return (f"It was indexed with {needed}, and you use {active}. Searches by meaning find nothing here until you "
                    f"choose {needed} or run the Embeddings stage again.")
        return ""

    # ------------------------------------------------------------- things steps point at

    def find(self, name: str) -> Optional[objects.ProjectObject]:
        """The named object of ``objects.json``; None when the user removed it or another project is open."""
        entry = self._objects.get(name)
        if entry is None or not self.is_open():
            return None
        with self._pm.db_lock:
            return objects.find(self._pm._conn, entry.get("kind", ""), entry.get("id", ""))

    def label(self, name: str) -> str:
        return str((self._objects.get(name) or {}).get("label") or name)

    def shutdown(self) -> None:
        self._tasks.finish()

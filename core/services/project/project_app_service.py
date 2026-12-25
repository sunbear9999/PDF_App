# core/services/project_app_service.py
import os
import shutil
from PySide6.QtCore import QObject, QSettings
from core.events.event_bus import EventBus
from core.services.notifications import notify
from core.services.project.project_lock import ProjectLock
from core.utils.file_ops import file_error_reason
from core.events.domains.project_events import ProjectEvent, ProjectEventPayload, ProjectIntent, ProjectPayload
class ProjectAppService(QObject):
    """Handles the lifecycle of the project database entirely in the background."""
    def __init__(self, project_manager, llm_manager):
        super().__init__()
        self.pm = project_manager
        self.llm_manager = llm_manager
        self.bus = EventBus.get_instance()
        self.settings = QSettings("PDFMultitool", "Workspace")

        self.lock = ProjectLock()
        self.bus.project_action_requested.connect(self._handle_intent)

    @staticmethod
    def _report(title: str, reason: str) -> None:
        notify(reason or "Unknown reason. The log file has the details.", "error", title=title)

    def _handle_intent(self, intent: ProjectIntent, payload: ProjectPayload):
        if intent == ProjectIntent.CREATE: self._create_project(payload.path)
        elif intent == ProjectIntent.LOAD: self._load_project(payload.path)
        elif intent == ProjectIntent.SAVE_AS: self._save_project_as(payload.new_path)
        elif intent == ProjectIntent.SAVE: self._save_project()
        elif intent == ProjectIntent.EXPORT_LOG: self._export_llm_log(payload.path)

    def _save_project(self):
        if not getattr(self.pm, 'project_filepath', None): return
        # Flush UI states (Window layout, Dock sizes, Scratchpads)
        self.bus.project_action_requested.emit(ProjectIntent.FLUSH_UI_STATES, ProjectPayload())
        # Commit DB and physical PDF annotations
        self.pm.save_all_docs()
        if hasattr(self.pm, "save_project"):
            self.pm.save_project()
        self.bus.project_saved.emit(ProjectEvent.SAVED, ProjectEventPayload())
        self.bus.project_action_requested.emit(ProjectIntent.SAVE_COMPLETED, ProjectPayload())

    def _export_llm_log(self, path: str):
        if not path or not self.pm.project_filepath:
            self.bus.project_action_requested.emit(ProjectIntent.EXPORT_LOG_RESULT, ProjectPayload(success=False, msg="No project open."))
            return

        from core.llm_log import LlmLogGenerator
        generator = LlmLogGenerator(self.pm.project_filepath, self.pm.project_name)
        success = generator.generate_pdf(path)

        self.bus.project_action_requested.emit(ProjectIntent.EXPORT_LOG_RESULT, ProjectPayload(success=success, path=path))

    def _create_project(self, path: str):
        if not path: return
        if not path.lower().endswith(".pdfproj"):
            path += ".pdfproj"

        blocked = self.lock.switch_to(path)
        if blocked:
            self._report("The project was not created", blocked)
            return
        previous = self.pm.project_filepath
        if previous:
            self.pm.save_all_docs() # Ensure previous is saved

        # Tell all UI components (like the Viewer and Doc Explorer) to clear themselves!
        self.bus.project_clearing_started.emit(ProjectEvent.CLEARING_STARTED, ProjectEventPayload())

        if self.pm.create_project(path) is False:
            self._report("The project was not created", self.pm.last_error)
            self._return_to(previous)
            return
        self._migrate_ontology()
        # Like _load_project: without this a new project had no vector index (or
        # kept writing into the previous project's), so its embeddings stage failed.
        if self.llm_manager:
            self._open_vector_index()
        self.settings.setValue("last_project", self.pm.project_filepath)

        # Tell the UI the new project is ready to draw
        self.bus.project_loaded.emit(ProjectEvent.LOADED, ProjectEventPayload())

    def _open_vector_index(self):
        """An index that cannot be read (made on another system or version, or damaged) is set aside;
        its sources are marked out of date, so indexing them again uses the text already stored."""
        try:
            replaced = self.llm_manager.set_project_database(self.pm.project_filepath)
        except Exception as exc:                # the project itself is fine: open it without semantic search
            print(f"[Project] The vector index could not be opened: {exc}")
            notify("The search index of this project could not be opened, so semantic search is off. "
                   "Your documents and notes are not affected.", "error", key="vector_index")
            return
        if replaced is True:
            self.pm.mark_vectors_stale()
            notify("The search index of this project could not be read and was set aside. Run the Embeddings stage "
                   "again to rebuild it from the text already extracted.", "warning", key="vector_index")

    def _return_to(self, previous: str):
        """After a failed create or open, keep working in the project that was open."""
        if not previous:
            self.lock.release()
            return
        self.lock.switch_to(previous)
        if self.pm._conn is not None and self.pm.project_filepath == previous:
            self.bus.project_loaded.emit(ProjectEvent.LOADED, ProjectEventPayload())
        elif os.path.exists(previous):
            self._load_project(previous)

    def _migrate_ontology(self):
        """Ontology v2 once per project: backup copy, one transaction, then a version stamp."""
        from core.services.knowledge.ontology_migration_service import migrate_project
        try:
            migrate_project(self.pm)
        except Exception as exc:  # the project still opens; old types stay registered and render
            notify(f"Workspace types could not be updated; nothing was changed ({exc}).", "warning",
                   key="ontology_v2_failed")

    def _load_project(self, path: str):
        if not path: return
        previous = self.pm.project_filepath
        blocked = self.lock.switch_to(path) if os.path.exists(path) else ""
        if blocked:
            self._report("The project was not opened", blocked)
            return
        if previous:
            self.pm.save_all_docs()

        if not self.pm.load_project(path):
            self._report("The project was not opened", self.pm.last_error)
            self._return_to(previous)
        else:
            self._migrate_ontology()
            if self.llm_manager:
                self._open_vector_index()

            self.bus.project_clearing_started.emit(ProjectEvent.CLEARING_STARTED, ProjectEventPayload())
            self.settings.setValue("last_project", self.pm.project_filepath)
            self.bus.project_loaded.emit(ProjectEvent.LOADED, ProjectEventPayload())

    def _save_project_as(self, new_path: str):
        if not self.pm.project_filepath or not new_path: return
        if not new_path.lower().endswith(".pdfproj"):
            new_path += ".pdfproj"

        old_path = self.pm.project_filepath
        if os.path.normcase(os.path.abspath(old_path)) == os.path.normcase(os.path.abspath(new_path)):
            self._save_project()
            return
        blocked = self.lock.switch_to(new_path)
        if blocked:
            self._report("The project was not saved", blocked)
            return
        old_chroma_dir = old_path + "_chroma_db"
        new_chroma_dir = new_path + "_chroma_db"
        old_assets_dir = old_path + "_assets"
        new_assets_dir = new_path + "_assets"

        # Trigger all UI components to save their state to the DB before copying
        self.bus.project_action_requested.emit(ProjectIntent.FLUSH_UI_STATES, ProjectPayload())
        self.pm.save_all_docs()

        with self.pm.db_lock:
            if self.pm._conn:
                self.pm._conn.close()
                self.pm._conn = None

        try:
            shutil.copy2(old_path, new_path)
            if os.path.exists(old_chroma_dir):
                if os.path.exists(new_chroma_dir): shutil.rmtree(new_chroma_dir)
                shutil.copytree(old_chroma_dir, new_chroma_dir)
            if os.path.exists(old_assets_dir):
                if os.path.exists(new_assets_dir): shutil.rmtree(new_assets_dir)
                shutil.copytree(old_assets_dir, new_assets_dir)
        except Exception as e:
            print(f"Save As Failed: {e}")
            self.pm.db_schema.init_database()
            self.lock.switch_to(old_path)
            self._report("The copy was not saved", f"{file_error_reason(e, new_path)} You are still working in "
                         f"“{os.path.basename(old_path)}”.")
            return

        self.pm.project_filepath = new_path
        self.pm.project_name = os.path.basename(new_path).replace(".pdfproj", "")
        self.pm.db_schema.init_database()
        self._relink_managed_sources(old_assets_dir, new_assets_dir)

        # Update metadata
        cursor = self.pm._conn.cursor()
        cursor.execute("INSERT OR REPLACE INTO metadata (key, value) VALUES (?, ?)", ("project_name", self.pm.project_name))
        self.pm._conn.commit()

        self.settings.setValue("last_project", new_path)
        self.bus.project_loaded.emit(ProjectEvent.LOADED, ProjectEventPayload())

    def _relink_managed_sources(self, old_root: str, new_root: str) -> None:
        """Point the copied project at its copied, project-owned source assets."""
        if not os.path.exists(new_root):
            return
        old_prefix = os.path.abspath(old_root) + os.sep
        for source in list(self.pm.list_sources()):
            old_path = os.path.abspath(source.get("path") or "")
            if not old_path.startswith(old_prefix):
                continue
            relative = os.path.relpath(old_path, old_root)
            new_source_path = os.path.abspath(os.path.join(new_root, relative))
            if os.path.commonpath([os.path.abspath(new_root), new_source_path]) != os.path.abspath(new_root):
                continue
            self.pm.relink_source(old_path, new_source_path)

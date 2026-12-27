# core/project_manager.py
import sqlite3
import json
import os
import threading
import tempfile
import fitz
import mimetypes
import uuid
from core.models.workspace_models import NodeModel, EdgeModel, WorkspaceModel

# Import the refactored DB modules
from core.db.schema import DatabaseSchema
from core.db.workspace_db import WorkspaceDB
from core.db.annotation_db import AnnotationDB
from core.db.tag_db import TagDB
from core.db.ai_db import AIDB
from core.db.document_db import DocumentDB
from core.db.graph_db import GraphDB
from core.db.data_dock_db import DataDockDB
from core.db.media_asset_db import MediaAssetDB
from core.db.evidence_db import EvidenceDB
from core.db.extraction_db import ExtractionDB
from core.db.intelligence_db import IntelligenceDB
from core.db import source_paths, source_records
from core.events.event_bus import EventBus
from core.services.notifications import notify
from core.services.project import document_saver
from core.utils import app_paths
from core.utils.file_ops import canonical_source_path, file_error_reason, same_path_key
from core.events.domains.document_events import DocumentEvent, DocumentEventPayload

# Estimated memory of one open PDF handle (object tables, page cache).
OPEN_DOC_BYTES_CAP = 48 * 1024 * 1024

class ProjectManager:
    def __init__(self, max_cache_size=5):
        self.project_filepath = None
        self.project_name = "Untitled Project"
        self.pdfs = []
        self.sources = []

        self.open_docs = {}
        self._document_owner_thread = threading.get_ident()
        self.dirty_docs = set()
        self.max_cache_size = max_cache_size
        self.active_file = None
        self._conn = None
        # Serializes every statement on the shared project connection and makes
        # the close/reopen swap in init_database() and save_project() atomic
        # against in-flight background-worker queries.
        self.db_lock = threading.RLock()
        self._source_format_registry = None
        # Set by the GUI layer to stop the viewer before saving the active PDF.
        self._halt_viewer_callback = None
        self.last_error = ""          # why the last create or open failed, for the user

        self.templates_path = app_paths.analysis_templates_path()

        # Initialize the DB subsystems
        self.db_schema = DatabaseSchema(self)
        self.db_workspaces = WorkspaceDB(self)
        self.db_annotations = AnnotationDB(self)
        self.db_tags = TagDB(self)
        self.db_ai = AIDB(self)
        self.db_docs = DocumentDB(self)
        self.db_graph = GraphDB(self)
        self.db_data_dock = DataDockDB(self)
        self.db_media_assets = MediaAssetDB(self)
        self.db_evidence = EvidenceDB(self)
        self.db_extraction = ExtractionDB(self)
        self.db_intelligence = IntelligenceDB(self)

        self.db_docs.ensure_default_templates()

        # --- NEW: Subscribe to Global Events ---
        self.bus = EventBus.get_instance()
        self.bus.highlight_created.connect(self._on_highlight_created)
        self.bus.highlight_updated.connect(self._on_highlight_updated)
        self.bus.highlight_deleted.connect(self._on_highlight_deleted)

    # ---------------------------------------------------------
    # Core Project & File System Logic (Maintains its state here)
    # ---------------------------------------------------------
    def _on_highlight_created(self, event: DocumentEvent, payload: DocumentEventPayload):
        if event != DocumentEvent.HIGHLIGHT_CREATED:
            return
        highlight_data = payload.highlight_data
        """Automatically saves new highlights to the database when announced on the bus."""
        pdf_path = highlight_data.get("pdf_path") or highlight_data.get("doc_id") or self.active_file
        self.upsert_highlight({
            "id": highlight_data.get("id"),
            "doc_id": pdf_path,
            "page_num": highlight_data.get("page_num"),
            "rect_coords": highlight_data.get("rect_coords"),
            "text_content": highlight_data.get("subject") or highlight_data.get("text_content", ""),
            "note_content": highlight_data.get("content") or highlight_data.get("note_content", ""),
            "color": highlight_data.get("color"),
        })
        self.mark_dirty(pdf_path)

    def _on_highlight_updated(self, event: DocumentEvent, payload: DocumentEventPayload):
        if event != DocumentEvent.HIGHLIGHT_UPDATED:
            return
        highlight_id, changes = payload.annot_id, payload.changes
        """Persist highlight metadata updates announced by UI or services."""
        if not highlight_id:
            return
        if "note" in changes or "content" in changes:
            self.update_highlight_note(highlight_id, changes.get("note", changes.get("content", "")))
        if changes.get("color"):
            self.update_highlight_color(highlight_id, changes["color"])
        pdf_path = changes.get("pdf_path")
        if pdf_path:
            self.mark_dirty(pdf_path)

    def _on_highlight_deleted(self, event: DocumentEvent, payload: DocumentEventPayload):
        if event != DocumentEvent.HIGHLIGHT_DELETED:
            return
        highlight_id = payload.annot_id
        if highlight_id:
            self.delete_highlight_record(highlight_id)
    def create_project(self, filepath):
        """Create an empty project. Returns False and sets ``last_error`` when it cannot."""
        self.last_error = ""
        filepath = filepath.strip()
        if filepath.endswith(".index.json"):
            filepath = filepath.replace(".index.json", "")
        if not filepath.lower().endswith(".pdfproj"):
            filepath += ".pdfproj"
        try:
            with self.db_lock:
                if self._conn and self._is_current_project(filepath):
                    self._conn.close()
                    self._conn = None
                for stale in (filepath, filepath + "-wal", filepath + "-shm"):
                    if os.path.exists(stale):
                        os.remove(stale)
                with open(filepath, "wb"):          # fails here, before the old project is let go
                    pass
                self.pdfs = []
                self._clear_cache()
                self.project_filepath = filepath
                self.project_name = os.path.basename(filepath).replace(".pdfproj", "")
                self.db_schema.init_database()
            self.set_metadata("project_name", self.project_name)
            self.sources = self.list_sources()
            return True
        except Exception as e:
            print(f"Error creating project: {e}")
            self.last_error = file_error_reason(e, filepath)
            return False

    def _is_current_project(self, filepath) -> bool:
        return bool(self.project_filepath) and (
            os.path.normcase(os.path.abspath(self.project_filepath)) == os.path.normcase(os.path.abspath(filepath)))

    def load_project(self, filepath):
        """Open a project. Returns False and sets ``last_error`` when it cannot; a file that is
        not a project is refused before the open project is let go."""
        self.last_error = ""
        filepath = filepath.strip()
        if filepath.endswith(".index.json"):
            filepath = filepath.replace(".index.json", "")
            if not os.path.exists(filepath) and os.path.exists(filepath + ".pdfproj"):
                filepath += ".pdfproj"
        try:
            legacy = self._read_legacy_project(filepath)
            if legacy is None and not self._is_current_project(filepath):
                self._check_readable(filepath)
            self._clear_cache()
            with self.db_lock:
                if legacy is not None:
                    self._set_aside_legacy_file(filepath)
                self.project_filepath = filepath
                self.project_name = os.path.basename(filepath).replace(".pdfproj", "")
                self.db_schema.init_database()
            if legacy is not None:
                self._import_legacy_project(legacy)
                return True
            cursor = self._conn.cursor()
            cursor.execute("SELECT path FROM pdfs")
            self.pdfs = [row[0] for row in cursor.fetchall()]
            self._migrate_pdfs_to_sources()
            self.sources = self.list_sources()
            return True
        except Exception as e:
            print(f"Error loading project: {e}")
            self.last_error = file_error_reason(e, filepath)
            return False

    @staticmethod
    def _read_legacy_project(filepath):
        """None for a database project, the parsed data for a pre-database JSON project."""
        with open(filepath, "rb") as stream:
            head = stream.read(16)
        if not head or head.startswith(b"SQLite format 3"):
            return None
        try:
            with open(filepath, "r", encoding="utf-8-sig") as stream:
                data = json.load(stream)
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise ValueError("The file is damaged or is not a Papyrus project.")
        return data

    @staticmethod
    def _check_readable(filepath):
        """Raise for a damaged file, on a short-lived connection closed before the real one opens."""
        probe = sqlite3.connect(filepath)
        try:
            probe.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
        except sqlite3.DatabaseError as exc:
            raise ValueError(f"The project file is damaged or locked ({exc}).") from exc
        finally:
            probe.close()

    def _set_aside_legacy_file(self, filepath):
        if self._conn:
            self._conn.close()
            self._conn = None
        os.replace(filepath, filepath + ".old.json")

    def _import_legacy_project(self, data):
        print("Legacy JSON project detected. Migrating to SQLite...")
        self.pdfs = data.get("pdfs", [])
        cursor = self._conn.cursor()
        for p in self.pdfs:
            cursor.execute("INSERT OR IGNORE INTO pdfs (path) VALUES (?)", (p,))
            self._upsert_source_row(p, "pdf", commit=False)
        dummy_ws = WorkspaceModel(workspace_id=1)
        for node_data in data.get("workspace_data", {}).get("nodes", {}).values():
            dummy_ws.nodes.append(NodeModel(**node_data))
        for edge_data in data.get("workspace_data", {}).get("edges", []):
            dummy_ws.edges.append(EdgeModel(**edge_data))
        self.sync_workspace(dummy_ws)
        self.sources = self.list_sources()

    def save_project(self):
        if not self._conn or not self.project_filepath: return
        # Serialize the checkpoint with writes while retaining cursor identity.
        with self.db_lock:
            self._save_project_locked()

    def _save_project_locked(self):
        """Persist without closing the shared connection.

        Statements are autocommitted in WAL mode, so data is already durable;
        saving folds the write-ahead log into the project file. The previous
        backup → close → swap → reopen invalidated cursors that long-running
        stages (embeddings over a 400-page book) were still reading:
        "Cannot operate on a closed database".
        """
        try:
            self._conn.commit()
            self._conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
        except Exception as e:
            print(f"Error saving project: {e}")

    def _create_closed_temp_path(self, target_path, suffix=".tmp"):
        target_dir = os.path.dirname(os.path.abspath(target_path)) or os.getcwd()
        os.makedirs(target_dir, exist_ok=True)
        tf = tempfile.NamedTemporaryFile(dir=target_dir, suffix=suffix, delete=False)
        temp_path = tf.name
        tf.close()
        return temp_path

    def set_source_format_registry(self, registry) -> None:
        self._source_format_registry = registry

    def detect_source_type(self, path):
        if self._source_format_registry is not None:
            detected = self._source_format_registry.detect_source_type(path)
            if detected != "unknown":
                return detected
        # Legacy fallback (no registry wired — e.g. a headless ProjectManager()
        # constructed directly in an older test without PapyrusCore).
        ext = os.path.splitext(path or "")[1].lower()
        if ext == ".pdf":
            return "pdf"
        if ext in {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}:
            return "video"
        mime = self._guess_mime_type(path)
        if mime.startswith("video/"):
            return "video"
        return "unknown"

    def _guess_mime_type(self, path):
        return mimetypes.guess_type(path or "")[0] or ""

    def _source_row_id(self, path):
        return f"source:{uuid.uuid5(uuid.NAMESPACE_URL, path or '')}"

    def _upsert_source_row(self, path, source_type, metadata=None, state=None, commit=True):
        if not self._conn or not path:
            return None
        source_id = self._source_row_id(path)
        taken = self._conn.execute("SELECT path FROM sources WHERE id = ?", (source_id,)).fetchone()
        if taken and taken[0] != path:      # that source was renamed or moved and keeps its id
            source_id = f"source:{uuid.uuid4()}"
        self._conn.execute(
            """
            INSERT INTO sources (id, path, source_type, mime_type, title, metadata_json, state_json, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(path) DO UPDATE SET
                source_type=excluded.source_type,
                mime_type=excluded.mime_type,
                title=excluded.title,
                metadata_json=excluded.metadata_json,
                state_json=excluded.state_json,
                updated_at=CURRENT_TIMESTAMP
            """,
            (
                source_id,
                path,
                source_type,
                self._guess_mime_type(path),
                os.path.basename(path),
                json.dumps(metadata or {}, ensure_ascii=False),
                json.dumps(state or {"is_removed": False}, ensure_ascii=False),
            ),
        )
        if commit:
            self._conn.commit()
        return source_id

    def _migrate_pdfs_to_sources(self):
        if not self._conn:
            return
        existing = {
            row[0] for row in self._conn.execute("SELECT path FROM sources").fetchall()
        }
        missing = [path for path in list(self.pdfs or []) if path not in existing]
        if not missing:
            return
        for path in missing:
            self._upsert_source_row(path, "pdf", commit=False)
            self.db_graph.ensure_source_entity(path, properties={"source_type": "pdf"}, commit=False)
        self._conn.commit()

    def list_sources(self, source_type=None, include_removed=False):
        if not self._conn:
            return []
        try:
            cursor = self._conn.cursor()
            if source_type:
                cursor.execute(
                    "SELECT id, path, source_type, mime_type, title, metadata_json, state_json FROM sources WHERE source_type = ? ORDER BY title",
                    (source_type,),
                )
            else:
                cursor.execute("SELECT id, path, source_type, mime_type, title, metadata_json, state_json FROM sources ORDER BY title")
            rows = []
            for row in cursor.fetchall():
                state = self._json_obj(row[6])
                if state.get("is_removed") and not include_removed:
                    continue
                rows.append({
                    "id": row[0],
                    "path": row[1],
                    "source_type": row[2] or "pdf",
                    "mime_type": row[3] or "",
                    "title": row[4] or os.path.basename(row[1] or ""),
                    "metadata": self._json_obj(row[5]),
                    "state": state,
                })
            return rows
        except sqlite3.Error as e:
            print(f"Error listing sources: {e}")
            return []

    def resolve_source_path(self, path):
        """The spelling this project uses for a file (Windows accepts several for one file)."""
        path = canonical_source_path(path)
        if not self._conn or not path or os.name != "nt" or source_records.by_path(self._conn, path):
            return path
        key = same_path_key(path)
        rows = self._conn.execute("SELECT path FROM sources").fetchall()
        return next((row[0] for row in rows if same_path_key(row[0]) == key), path)

    def get_source_record_by_path(self, path):
        return source_records.by_path(self._conn, self.resolve_source_path(path))

    def get_source_records(self, source_ids):
        return source_records.by_ids(self._conn, source_ids)

    def query_source_records(self, after_id='', limit=1):
        return source_records.page(self._conn, after_id, limit)

    def query_tags(self, limit=200):
        return self.db_tags.query_tags(limit)

    def get_source_record(self, source_id):
        return self.get_source_records([source_id]).get(source_id)

    def get_source_type(self, path):
        rec = self.get_source_record_by_path(path)
        return rec.get("source_type") if rec else self.detect_source_type(path)

    def get_source_path(self, source_id):
        path = self.db_graph.get_source_path(source_id)
        if path:
            return path
        if not self._conn or not source_id:
            return None
        cursor = self._conn.cursor()
        cursor.execute("SELECT path FROM sources WHERE id = ?", (source_id,))
        row = cursor.fetchone()
        return row[0] if row else None

    def save_video_transcript_status(self, source_id, path, status, model="", language="", error_text=""):
        if not self._conn or not source_id:
            return
        self._conn.execute(
            """
            INSERT INTO video_transcripts (source_id, path, status, model, language, error_text, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(source_id) DO UPDATE SET
                path=excluded.path,
                status=excluded.status,
                model=COALESCE(NULLIF(excluded.model, ''), video_transcripts.model),
                language=COALESCE(NULLIF(excluded.language, ''), video_transcripts.language),
                error_text=excluded.error_text,
                updated_at=CURRENT_TIMESTAMP
            """,
            (source_id, path, status, model or "", language or "", error_text or ""),
        )
        self._conn.commit()

    def save_video_transcript(self, source_id, path, segments, full_text, model="", language=""):
        if not self._conn or not source_id:
            return
        self._conn.execute(
            """
            INSERT INTO video_transcripts (
                source_id, path, status, language, model, full_text, segments_json, error_text, updated_at
            ) VALUES (?, ?, 'completed', ?, ?, ?, ?, '', CURRENT_TIMESTAMP)
            ON CONFLICT(source_id) DO UPDATE SET
                path=excluded.path,
                status='completed',
                language=excluded.language,
                model=excluded.model,
                full_text=excluded.full_text,
                segments_json=excluded.segments_json,
                error_text='',
                updated_at=CURRENT_TIMESTAMP
            """,
            (source_id, path, language or "", model or "", full_text or "", json.dumps(segments or [], ensure_ascii=False)),
        )
        self._conn.commit()

    def get_video_transcript(self, source_id):
        if not self._conn or not source_id:
            return {}
        cursor = self._conn.cursor()
        cursor.execute(
            "SELECT source_id, path, status, language, model, full_text, segments_json, error_text FROM video_transcripts WHERE source_id = ?",
            (source_id,),
        )
        row = cursor.fetchone()
        if not row:
            return {}
        return {
            "source_id": row[0],
            "path": row[1],
            "status": row[2],
            "language": row[3] or "",
            "model": row[4] or "",
            "full_text": row[5] or "",
            "segments": self._json_list(row[6]),
            "error": row[7] or "",
        }

    def _json_obj(self, raw):
        try:
            data = json.loads(raw or "{}")
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _json_list(self, raw):
        try:
            data = json.loads(raw or "[]")
            return data if isinstance(data, list) else []
        except Exception:
            return []

    # File and DB synchrony logic maintained in Manager
    def add_pdf(self, pdf_path):
        return self.add_source(pdf_path, "pdf")

    def add_source(self, path, source_type=None, metadata=None):
        if not path:
            return False
        path = self.resolve_source_path(path)
        source_type = source_type or self.detect_source_type(path)
        if source_type == "pdf" and path not in self.pdfs:
            self.pdfs.append(path)
        elif source_type != "pdf" and path in {s.get("path") for s in self.list_sources()}:
            # Already-tracked non-PDF source (video/audio/docx/csv/...) — skip
            # re-adding. PDF's own duplicate check is the branch above.
            return False
        elif source_type == "pdf" and path in {s.get("path") for s in self.list_sources()}:
            return False

        if self._conn:
            try:
                if source_type == "pdf":
                    self._conn.execute("INSERT OR IGNORE INTO pdfs (path) VALUES (?)", (path,))
                self._upsert_source_row(path, source_type, metadata=metadata, commit=False)
                self.db_graph.ensure_source_entity(path, properties={
                    "source_type": source_type,
                    "mime_type": self._guess_mime_type(path),
                }, commit=False)
                self._conn.commit()
            except sqlite3.Error as e:
                self._conn.rollback()
                print(f"Error adding source to DB: {e}")
                return False
        self.sources = self.list_sources()
        return True

    def remove_pdf(self, pdf_path):
        return self.remove_source(pdf_path)

    def remove_source(self, pdf_path):
        source = self.get_source_entity_by_path(pdf_path) if self._conn else None
        self.prepare_source_removal(pdf_path)
        return self.remove_source_data(pdf_path, source.id if source else None)

    def prepare_source_removal(self, pdf_path):
        """Release viewer/native resources on the UI thread before DB cleanup."""
        self._halt_viewer_if_active(pdf_path)
        if pdf_path in self.open_docs:
            doc = self.open_docs.pop(pdf_path)
            if not doc.is_closed:
                doc.close()
        self.dirty_docs.discard(pdf_path)

        if pdf_path in self.pdfs:
            self.pdfs.remove(pdf_path)

        if self.active_file == pdf_path:
            self.active_file = None

    def remove_source_data(self, pdf_path, source_id=None):
        """Delete persisted source data. Safe to call from a background worker."""
        if not self._conn:
            return False

        with self.db_lock:
            try:
                cursor = self._conn.cursor()
                cursor.execute("BEGIN TRANSACTION")
                cursor.execute("DELETE FROM pdfs WHERE path = ?", (pdf_path,))
                cursor.execute("DELETE FROM sources WHERE path = ?", (pdf_path,))
                if source_id:
                    cursor.execute("DELETE FROM video_transcripts WHERE source_id = ?", (source_id,))
                cursor.execute("DELETE FROM highlights WHERE doc_id = ?", (pdf_path,))
                cursor.execute("DELETE FROM nodes WHERE pdf_path = ?", (pdf_path,))
                cursor.execute("DELETE FROM citations WHERE doc_id = ?", (pdf_path,))
                self.db_graph.remove_source_entity(pdf_path, purge=False, commit=False)
                self._conn.commit()
            except sqlite3.Error as exc:
                self._conn.rollback()
                print(f"Error removing source from DB: {exc}")
                return False
        self.sources = self.list_sources()
        return True

    def rename_pdf(self, old_path, new_path):
        return self.rename_source(old_path, new_path)

    def rename_source(self, old_path, new_path):
        source_type = self.get_source_type(old_path)
        if source_type == "pdf" and old_path not in self.pdfs:
            return False

        self._halt_viewer_if_active(old_path)
        if old_path in self.open_docs:
            doc = self.open_docs.pop(old_path)
            if old_path in self.dirty_docs:
                self._save_single_doc(doc, old_path)
            if not doc.is_closed:
                doc.close()
        self.dirty_docs.discard(old_path)

        try:
            os.rename(old_path, new_path)
        except Exception as e:
            print(f"OS Rename failed: {e}")
            notify(f"The file was not renamed. {file_error_reason(e, old_path)}", "error", title="Rename failed")
            return False

        if old_path in self.pdfs:
            idx = self.pdfs.index(old_path)
            self.pdfs[idx] = new_path

        if self._conn:
            try:
                cursor = self._conn.cursor()
                cursor.execute("BEGIN TRANSACTION")
                source_paths.rewrite(cursor, old_path, new_path)
                self.db_graph.rename_source_entity(old_path, new_path, commit=False)
                self._conn.commit()
            except sqlite3.Error as e:
                self._conn.rollback()
                print(f"Error renaming PDF in DB: {e}")
                return False

        if self.active_file == old_path:
            self.active_file = new_path
        self.sources = self.list_sources()
        return True

    def relink_source(self, old_path, new_path):
        """Update source references after project-owned files are copied elsewhere."""
        if not self._conn or not old_path or not new_path or not os.path.exists(new_path):
            return False
        try:
            cursor = self._conn.cursor()
            cursor.execute("BEGIN TRANSACTION")
            source_paths.rewrite(cursor, old_path, new_path)
            self.db_graph.rename_source_entity(old_path, new_path, commit=False)
            self._conn.commit()
        except sqlite3.Error as exc:
            self._conn.rollback()
            print(f"Error relinking managed source: {exc}")
            return False
        if old_path in self.pdfs:
            self.pdfs[self.pdfs.index(old_path)] = new_path
        if self.active_file == old_path:
            self.active_file = new_path
        self.sources = self.list_sources()
        return True

    # ---------------------------------------------------------
    # PDF Cache Management
    # ---------------------------------------------------------
    def set_active_file(self, filepath):
        self.active_file = filepath

    def mark_dirty(self, filepath):
        if filepath:
            self.dirty_docs.add(filepath)

    def _clear_cache(self):
        try:
            for doc in self.open_docs.values():
                if not doc.is_closed: doc.close()
            self.open_docs.clear()
            self.dirty_docs.clear()
            self.active_file = None
        except Exception as e:
            print(f"Error clearing cache: {e}")

    def get_doc(self, filepath):
        if threading.get_ident() != self._document_owner_thread:
            raise RuntimeError('Cached PDF handles belong to the project owner thread. Open an independent read-only handle in workers.')
        try:
            if filepath in self.open_docs:
                doc = self.open_docs.pop(filepath)
                self.open_docs[filepath] = doc
                return doc
            self._evict_old_docs()
            self.open_docs[filepath] = fitz.open(filepath)
            return self.open_docs[filepath]
        except Exception as e:
            print(f"Failed to open document {filepath}: {e}")
            return None

    def open_docs_bytes(self) -> int:
        """Rough memory held by cached PDF handles. PyMuPDF reads pages lazily,
        so a handle holds far less than the file; cap the per-file estimate."""
        total = 0
        for path in list(self.open_docs):
            try:
                total += min(os.path.getsize(path), OPEN_DOC_BYTES_CAP)
            except OSError:
                continue
        return total

    def _evict_old_docs(self):
        try:
            while len(self.open_docs) >= self.max_cache_size:
                evict_candidate = next((p for p in self.open_docs if p != self.active_file), None)
                if not evict_candidate: break
                doc = self.open_docs.pop(evict_candidate)
                if evict_candidate in self.dirty_docs:
                    self._save_single_doc(doc, evict_candidate)
                if not doc.is_closed: doc.close()
        except Exception as e:
            print(f"Error evicting docs: {e}")

    def _halt_viewer_if_active(self, path):
        if self._halt_viewer_callback:
            return self._halt_viewer_callback(path)
        return None

    def _save_single_doc(self, doc, path):
        if not doc or doc.is_closed:
            return
        viewer = self._halt_viewer_if_active(path)
        keep_open = path in self.open_docs or bool(viewer)
        content_path = path
        try:
            content_path = document_saver.write_back(doc, path, self._create_closed_temp_path(path, suffix=".tmp_save"))
            if content_path == path:
                self.dirty_docs.discard(path)       # otherwise the next save tries again
        except Exception as e:
            document_saver.report_failure(path, e)
        finally:
            if keep_open:
                self._reopen_after_save(doc, path, content_path, viewer)

    def _reopen_after_save(self, doc, path, content_path, viewer):
        try:
            current = fitz.open(content_path) if doc.is_closed else doc
            self.open_docs[path] = current
            if viewer:
                viewer.swap_document_handle(current)
        except Exception as reopen_e:
            print(f"Failed to reopen {path} after save: {reopen_e}")
            self.open_docs.pop(path, None)

    def save_all_docs(self):
        """Flushes SQLite DB and writes physical PDF annotations to disk."""
        if self._conn:
            self._conn.commit()

        if hasattr(self, 'open_docs'):
            for file_path, doc in list(self.open_docs.items()):
                if not doc.is_closed and file_path in self.dirty_docs:
                    self._save_single_doc(doc, file_path)

        open_paths = set(getattr(self, "open_docs", {}).keys())
        for dirty_key in list(self.dirty_docs):
            if dirty_key not in open_paths:
                self.dirty_docs.discard(dirty_key)

    # ---------------------------------------------------------
    # Delegated Subsystem Methods (Keeps all references identical)
    # ---------------------------------------------------------

    # --- Workspaces ---
    def get_workspaces(self): return self.db_workspaces.get_workspaces()
    def create_workspace(self, name): return self.db_workspaces.create_workspace(name)
    def rename_workspace(self, workspace_id, name): return self.db_workspaces.rename_workspace(workspace_id, name)
    def delete_workspace(self, workspace_id): return self.db_workspaces.delete_workspace(workspace_id)
    def get_workspace_data(self, workspace_id=1): return self.db_workspaces.get_workspace_data(workspace_id)
    def sync_workspace(self, workspace): return self.db_workspaces.sync_workspace(workspace)
    def sync_workspace_delta(self, delta): return self.db_workspaces.sync_workspace_delta(delta)
    def set_node_verification(self, node_id, is_verified): return self.db_workspaces.set_node_verification(node_id, is_verified)
    def save_node_embedding_threadsafe(self, node_id, vector): return self.db_workspaces.save_node_embedding_threadsafe(node_id, vector)
    def save_node_embedding(self, node_id, vector): return self.db_workspaces.save_node_embedding(node_id, vector)
    def get_node_embeddings_batch(self, node_ids): return self.db_workspaces.get_node_embeddings_batch(node_ids)

    # --- Global Graph ---
    def upsert_entity(self, entity): return self.db_graph.upsert_entity(entity)
    def get_entity(self, entity_id): return self.db_graph.get_entity(entity_id)
    def query_saved_discoveries(self, **query): return self.db_graph.query_saved_discoveries(**query)
    def get_entities_by_type(self, entity_type): return self.db_graph.get_entities_by_type(entity_type)
    def get_unverified_entities(self, limit=None, entity_type=None, offset=0): return self.db_graph.get_unverified_entities(limit=limit, entity_type=entity_type, offset=offset)
    def delete_entity(self, entity_id): return self.db_graph.delete_entity(entity_id)
    def upsert_relation(self, relation): return self.db_graph.upsert_relation(relation)
    def get_relation(self, relation_id): return self.db_graph.get_relation(relation_id)
    def get_relations_for_entity(self, entity_id, as_source=True, as_target=True): return self.db_graph.get_relations_for_entity(entity_id, as_source, as_target)
    def get_relations_by_trait(self, trait, registry=None): return self.db_graph.get_relations_by_trait(trait, registry)
    def delete_relation(self, relation_id): return self.db_graph.delete_relation(relation_id)
    def upsert_view(self, view): return self.db_graph.upsert_view(view)
    def get_view(self, view_id): return self.db_graph.get_view(view_id)
    def get_views(self): return self.db_graph.get_views()
    def upsert_view_entity_meta(self, meta): return self.db_graph.upsert_view_entity_meta(meta)
    def get_entities_for_view(self, view_id): return self.db_graph.get_entities_for_view(view_id)
    def get_relations_for_view(self, view_id): return self.db_graph.get_relations_for_view(view_id)
    def ensure_source_entity(self, pdf_path, properties=None): return self.db_graph.ensure_source_entity(pdf_path, properties)
    def get_source_entity(self, source_id): return self.db_graph.get_source_entity(source_id)
    def get_source_entity_by_path(self, pdf_path): return self.db_graph.get_source_entity_by_path(self.resolve_source_path(pdf_path))
    def list_source_entities(self):
        paths = [s.get("path") for s in self.list_sources() if s.get("path")]
        if not paths:
            paths = self.pdfs
        return self.db_graph.list_source_entities(paths)

    # --- Data Dock ---
    def list_data_dock_datasets(self): return self.db_data_dock.list_datasets()
    def get_data_dock_dataset(self, dataset_id): return self.db_data_dock.get_dataset(dataset_id)
    def save_data_dock_dataset(self, state): return self.db_data_dock.upsert_dataset(state)
    def delete_data_dock_dataset(self, dataset_id): return self.db_data_dock.delete_dataset(dataset_id)
    def list_data_dock_charts(self): return self.db_data_dock.list_charts()
    def get_data_dock_chart(self, chart_id): return self.db_data_dock.get_chart(chart_id)
    def save_data_dock_chart(self, config): return self.db_data_dock.upsert_chart(config)

    # --- Project media assets ---
    def save_media_asset(self, data, mime_type="application/octet-stream", metadata=None): return self.db_media_assets.put(data, mime_type, metadata)
    def get_media_asset(self, asset_id): return self.db_media_assets.get(asset_id)

    # --- Annotations ---
    def upsert_highlight(self, highlight_data, *, commit=True): return self.db_annotations.upsert_highlight(highlight_data, commit=commit)
    def get_highlights(self): return self.db_annotations.get_highlights()
    def get_highlight(self, highlight_id): return self.db_annotations.get_highlight(highlight_id)
    def query_highlights(self, source_path, **filters): return self.db_annotations.query_highlights(source_path, **filters)
    def iter_highlights(self, source_path, **filters): return self.db_annotations.iter_highlights(source_path, **filters)
    def get_unused_highlights(self, workspace_id): return self.db_annotations.get_unused_highlights(workspace_id)
    def delete_highlight_record(self, highlight_id): return self.db_annotations.delete_highlight_record(highlight_id)
    def update_highlight_text(self, highlight_id, new_text): return self.db_annotations.update_highlight_text(highlight_id, new_text)
    def update_highlight_note(self, highlight_id, new_text, *, commit=True): return self.db_annotations.update_highlight_note(highlight_id, new_text, commit=commit)
    def update_highlight_color(self, highlight_id, hex_color): return self.db_annotations.update_highlight_color(highlight_id, hex_color)

    # --- Tags ---
    def create_tag(self, name, color): return self.db_tags.create_tag(name, color)
    def delete_tag(self, tag_id): return self.db_tags.delete_tag(tag_id)
    def rename_tag(self, tag_id, new_name): return self.db_tags.rename_tag(tag_id, new_name)
    def update_tag_color(self, tag_id, color): return self.db_tags.update_tag_color(tag_id, color)
    def set_tag_parent(self, tag_id, parent_tag_id): return self.db_tags.set_tag_parent(tag_id, parent_tag_id)
    def get_all_tags(self): return self.db_tags.get_all_tags()
    def assign_tag_to_doc(self, doc_id, tag_id): return self.db_tags.assign_tag_to_doc(doc_id, tag_id)
    def assign_tag_to_docs(self, doc_ids, tag_id): return self.db_tags.assign_tag_to_docs(doc_ids, tag_id)
    def remove_tag_from_doc(self, doc_id, tag_id): return self.db_tags.remove_tag_from_doc(doc_id, tag_id)
    def assign_tag_to_node(self, node_id, tag_id): return self.db_tags.assign_tag_to_node(node_id, tag_id)
    def remove_tag_from_node(self, node_id, tag_id): return self.db_tags.remove_tag_from_node(node_id, tag_id)
    def get_tags_for_doc(self, doc_id): return self.db_tags.get_tags_for_doc(doc_id)
    def get_doc_tag_map(self): return self.db_tags.get_doc_tag_map()
    def get_tags_for_node(self, node_id): return self.db_tags.get_tags_for_node(node_id)
    def get_docs_for_tag(self, tag_id): return self.db_tags.get_docs_for_tag(tag_id)

    # --- AI & Logging ---
    def save_chat_message(self, tab_name, role, content, ui_format="live_stream", trace_id=None, ui_payload=None): return self.db_ai.save_chat_message(tab_name, role, content, ui_format, trace_id, ui_payload)
    def get_chat_history(self, tab_name): return self.db_ai.get_chat_history(tab_name)

    def query_chat_history(self, tab_name, cursor='', limit=12):
        from core.db.chat_queries import page
        return page(self, tab_name, cursor, limit)
    def clear_chat_history(self, tab_name): return self.db_ai.clear_chat_history(tab_name)
    def log_ai_interaction(self, prompt, response, model): return self.db_ai.log_ai_interaction(prompt, response, model)
    def log_ai_interaction_threadsafe(self, prompt, response, model): return self.db_ai.log_ai_interaction_threadsafe(prompt, response, model)
    def save_prompt_trace(self, trace_record): return self.db_ai.save_prompt_trace(trace_record)
    def get_prompt_trace(self, trace_id): return self.db_ai.get_prompt_trace(trace_id)
    def get_prompt_trace_for_job(self, job_id): return self.db_ai.get_prompt_trace_for_job(job_id)
    def generate_llm_log(self, export_path): return self.db_ai.generate_llm_log(export_path)

    # --- Documents, Essays, Templates & Meta ---
    def get_metadata(self, key, default=None): return self.db_docs.get_metadata(key, default)
    def set_metadata(self, key, value): return self.db_docs.set_metadata(key, value)
    def upsert_essay(self, essay_id, title, content): return self.db_docs.upsert_essay(essay_id, title, content)
    def get_all_essays(self): return self.db_docs.get_all_essays()
    def get_essay(self, essay_id): return self.db_docs.get_essay(essay_id)
    def upsert_citation(self, citation_data): return self.db_docs.upsert_citation(citation_data)
    def get_citation(self, doc_id): return self.db_docs.get_citation(doc_id)
    def delete_citation(self, doc_id): return self.db_docs.delete_citation(doc_id)
    def get_analysis_templates(self):
        base = self.db_docs.get_analysis_templates()
        plugin_templates = getattr(self, "_plugin_analysis_templates", [])
        if not plugin_templates:
            return base
        base_ids = {t.get("id") for t in base}
        merged = list(base)
        for t in plugin_templates:
            if t.get("id") not in base_ids:
                merged.append(t)
        return merged
    def save_analysis_templates(self, templates_list): return self.db_docs.save_analysis_templates(templates_list)
    def save_document_analysis(self, doc_path, template_id, chunk_index, json_data): return self.db_docs.save_document_analysis(doc_path, template_id, chunk_index, json_data)
    def get_document_analyses(self, doc_path, template_id): return self.db_docs.get_document_analyses(doc_path, template_id)
    def has_document_analyses(self): return self.db_docs.has_document_analyses()
    def clear_document_analyses(self, doc_path, template_id): return self.db_docs.clear_document_analyses(doc_path, template_id)

    # Evidence quote storage (hierarchical analysis pipeline)
    def save_evidence_quote(self, quote): return self.db_evidence.save_quote(quote)
    def get_evidence_quote(self, quote_id): return self.db_evidence.get_quote(quote_id)
    def get_evidence_quotes_for_run(self, run_id): return self.db_evidence.get_quotes_for_run(run_id)
    def get_evidence_quotes_for_chunk(self, run_id, chunk_id): return self.db_evidence.get_quotes_for_chunk(run_id, chunk_id)

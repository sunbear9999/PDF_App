# gui/docks/unified_research/components/context_filter_dialog.py
import os
import json
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QPushButton, 
                             QLabel, QListWidget, QListWidgetItem, QRadioButton, QFrame, QCheckBox)
from PySide6.QtCore import Qt
from core.events.domains.document_events import DocumentEvent
from core.events.domains.project_events import ProjectEvent
from core.events.event_bus import EventBus
from gui.utils.document_helpers import active_pdf_paths, document_labels, prune_doc_names
from core.engine.workflow_context import load_global_ai_settings
from core.registries import local_features
from gui.icons import with_icon
from gui.theme.live_style import themed_style

class ContextFilterDialog(QDialog):
    def __init__(self, project_manager, current_docs, current_tags, current_logic, theme, parent=None,
                 plugin_rag_sources=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("Global AI Engine Settings")
        self.setMinimumSize(450, 700)
        self.pm = project_manager
        # plugin_rag_sources: list of dicts {id, label, description, enabled}
        self._plugin_rag_sources = plugin_rag_sources or []
        self._plugin_source_checkboxes: dict = {}  # source_id -> QCheckBox
        
        # Load Universal Settings from Project Metadata
        self.global_settings = load_global_ai_settings(self.pm)
        
        self.selected_docs = prune_doc_names(self.pm, current_docs)
        self.selected_tags = current_tags
        self.tag_logic = current_logic 
        self.bus = EventBus.get_instance()
        
        self._build_ui(theme)
        self._on_autopilot_toggled(self.chk_autopilot.isChecked())
        self.bus.document_added.connect(self._on_document_list_changed)
        self.bus.pdf_removed.connect(self._on_document_list_changed)
        self.bus.pdf_renamed.connect(self._on_document_list_changed)
        self.bus.project_loaded.connect(self._on_project_loaded)
        
    def _build_ui(self, theme):
        layout = QVBoxLayout(self)
        
        # --- NEW: MASTER AUTOPILOT ---
        self.chk_autopilot = with_icon(QCheckBox("Global Auto-Pilot (AI determines context & tools dynamically)"), "ai")
        self.chk_autopilot.setChecked(self.global_settings.get("autopilot_enabled", False))
        themed_style(self.chk_autopilot, lambda t: f"font-weight: bold; color: {t.get('accent', '#b366ff')}; padding: 4px;", theme)
        self.chk_autopilot.toggled.connect(self._on_autopilot_toggled)
        layout.addWidget(self.chk_autopilot)
        
        sep0 = QFrame()
        sep0.setFrameShape(QFrame.Shape.HLine)
        layout.addWidget(sep0)

        # --- UNIVERSAL ENGINE TOGGLES ---
        layout.addWidget(with_icon(QLabel("<b>Universal Engine Toggles:</b>"), "launch"))
        
        self.chk_rag = QCheckBox("Enable RAG (Search Documents before answering)")
        self.chk_rag.setChecked(self.global_settings.get("rag_enabled", True))
        
        self.chk_workspace = QCheckBox("Suggest workspace cards from answers (you review them first)")
        self.chk_workspace.setToolTip("After an answer, a second short AI step plans cards, quotes and connections, and changes to the "
                                      "cards you selected. A Review button in the chat shows them; nothing is added until you approve it.")
        self.chk_workspace.setChecked(self.global_settings.get("output_workspace", False))
        
        self.chk_analyses = local_features.call("saved_analyses_option", self.global_settings, package=local_features.GUI)
        
        layout.addWidget(self.chk_rag)
        layout.addWidget(self.chk_workspace)
        if self.chk_analyses is not None:
            layout.addWidget(self.chk_analyses)
        
        sep1 = QFrame()
        sep1.setFrameShape(QFrame.Shape.HLine)
        layout.addWidget(sep1)

        # --- UNIVERSAL VARIABLES & MANIFEST PERMISSIONS ---
        layout.addWidget(with_icon(QLabel("<b>Universal Context & Permissions:</b>"), "folder_open"))
        
        self.chk_include_manifest = QCheckBox("Include Project Manifest in LLM Context")
        self.chk_include_manifest.setChecked(self.global_settings.get("include_manifest", True))
        
        self.chk_allow_manifest_updates = QCheckBox("Allow Agent to Edit/Expand Project Manifest")
        self.chk_allow_manifest_updates.setChecked(self.global_settings.get("allow_manifest_updates", True))
        
        self.chk_include_selected_nodes = QCheckBox("Give the AI the workspace cards you have selected")
        self.chk_include_selected_nodes.setToolTip("Select cards on the open board first. Their text, type, fields, sources and connections "
                                                   "are sent with your question, shortened when there are many.")
        self.chk_include_selected_nodes.setChecked(self.global_settings.get("include_selected_nodes", False))
        
        layout.addWidget(self.chk_include_manifest)
        layout.addWidget(self.chk_allow_manifest_updates)
        layout.addWidget(self.chk_include_selected_nodes)
        
        sep_vars = QFrame()
        sep_vars.setFrameShape(QFrame.Shape.HLine)
        layout.addWidget(sep_vars)

        # --- Documents Section ---
        layout.addWidget(with_icon(QLabel("<b>Target Documents:</b> (Searches across ANY selected)"), "document"))
        self.list_docs = QListWidget()
        layout.addWidget(self.list_docs)
        self._populate_documents()

        btn_all_docs = QPushButton("Select All")
        btn_all_docs.clicked.connect(lambda: self._set_all(self.list_docs, Qt.CheckState.Checked))
        layout.addWidget(btn_all_docs)
        
        sep2 = QFrame()
        sep2.setFrameShape(QFrame.Shape.HLine)
        layout.addWidget(sep2)

        # --- Tags Section ---
        layout.addWidget(with_icon(QLabel("<b>Target Tags:</b>"), "tag"))
        
        logic_layout = QHBoxLayout()
        self.btn_and = QRadioButton("Match ALL selected tags (AND)")
        self.btn_or = QRadioButton("Match ANY selected tag (OR)")
        if self.tag_logic == "OR": self.btn_or.setChecked(True)
        else: self.btn_and.setChecked(True)
        
        logic_layout.addWidget(self.btn_and)
        logic_layout.addWidget(self.btn_or)
        layout.addLayout(logic_layout)

        self.list_tags = QListWidget()
        layout.addWidget(self.list_tags)
        
        for tag in self.pm.get_all_tags():
            tag_name = tag.get("name")
            item = QListWidgetItem(tag_name)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if tag_name in self.selected_tags else Qt.CheckState.Unchecked)
            self.list_tags.addItem(item)
            
        btn_clear_tags = QPushButton("Clear Tags")
        btn_clear_tags.clicked.connect(lambda: self._set_all(self.list_tags, Qt.CheckState.Unchecked))
        layout.addWidget(btn_clear_tags)

        # --- Plugin RAG Sources ---
        if self._plugin_rag_sources:
            sep_plugin = QFrame()
            sep_plugin.setFrameShape(QFrame.Shape.HLine)
            layout.addWidget(sep_plugin)
            layout.addWidget(with_icon(QLabel("<b>Plugin RAG Sources:</b>"), "plug"))
            for src in self._plugin_rag_sources:
                chk = QCheckBox(src["label"])
                chk.setChecked(src.get("enabled", True))
                chk.setToolTip(src.get("description", ""))
                self._plugin_source_checkboxes[src["id"]] = chk
                layout.addWidget(chk)

        # --- Save/Cancel ---
        btn_layout = QHBoxLayout()
        btn_save = QPushButton("Save Settings")
        btn_save.clicked.connect(self._save_and_accept)
        btn_layout.addStretch()
        btn_layout.addWidget(btn_save)
        layout.addLayout(btn_layout)

        if theme:
            themed_style(self, lambda t: f"background-color: {t.get('bg_main', '#1e1e1e')}; color: {t.get('text_main', '#fff')};", theme)
            themed_style(self.list_docs, lambda t: f"background-color: {t.get('bg_input', '#2b2b2b')}; border: 1px solid {t.get('border', '#444')};", theme)
            themed_style(self.list_tags, lambda t: f"background-color: {t.get('bg_input', '#2b2b2b')}; border: 1px solid {t.get('border', '#444')};", theme)
            themed_style(btn_save, lambda t: f"background-color: {t.get('accent', '#b366ff')}; color: white; font-weight: bold; padding: 6px; border-radius: 4px;", theme)

    def _on_document_list_changed(self, event, payload):
        if event in {DocumentEvent.DOCUMENT_ADDED, DocumentEvent.PDF_REMOVED, DocumentEvent.PDF_RENAMED}:
            self._populate_documents()

    def _on_project_loaded(self, event, payload):
        if event == ProjectEvent.LOADED:
            self._populate_documents()

    def _populate_documents(self):
        checked_docs = self._checked_paths() if hasattr(self, "list_docs") else []
        selected = set(prune_doc_names(self.pm, checked_docs or self.selected_docs))
        self.selected_docs = list(selected)

        self.list_docs.clear()
        paths = active_pdf_paths(self.pm)
        labels = document_labels(paths)
        for path in paths:
            item = QListWidgetItem(labels[path])
            item.setData(Qt.ItemDataRole.UserRole, path)          # paths are unique; file names are not
            item.setToolTip(path)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                Qt.CheckState.Checked
                if path in selected or not selected
                else Qt.CheckState.Unchecked
            )
            self.list_docs.addItem(item)

    def _checked_paths(self):
        return [self.list_docs.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.list_docs.count())
                if self.list_docs.item(i).checkState() == Qt.CheckState.Checked]

    def _on_autopilot_toggled(self, checked):
        """Disable manual controls while preserving their permission fallbacks."""
        targets = [
            self.chk_rag, self.chk_workspace, self.chk_analyses,
            self.chk_include_manifest, self.chk_allow_manifest_updates, self.chk_include_selected_nodes
        ]
        for chk in targets:
            if chk is not None:
                chk.setEnabled(not checked)

    def _set_all(self, list_widget, state):
        for i in range(list_widget.count()):
            list_widget.item(i).setCheckState(state)

    def _save_and_accept(self):
        new_settings = {
            "autopilot_enabled": self.chk_autopilot.isChecked(),
            "rag_enabled": self.chk_rag.isChecked(),
            "output_workspace": self.chk_workspace.isChecked(),
            "search_analyses": bool(self.chk_analyses is not None and self.chk_analyses.isChecked()),
            "include_manifest": self.chk_include_manifest.isChecked(),
            "allow_manifest_updates": self.chk_allow_manifest_updates.isChecked(),
            "include_selected_nodes": self.chk_include_selected_nodes.isChecked()
        }
        self.pm.set_metadata("global_ai_settings", json.dumps(new_settings))
        # Save per-plugin-source enabled states
        for source_id, chk in self._plugin_source_checkboxes.items():
            self.pm.set_metadata(
                f"rag_source_enabled:{source_id}",
                "true" if chk.isChecked() else "false",
            )
        self.accept()

    def get_results(self):
        docs = self._checked_paths()
        tags = [self.list_tags.item(i).text() for i in range(self.list_tags.count()) if self.list_tags.item(i).checkState() == Qt.CheckState.Checked]
        logic = "OR" if self.btn_or.isChecked() else "AND"
        return docs, tags, logic

"""Opens the real window with every dock and the main dialogs, switches the theme, and lists every widget that
still holds a colour of the old one. Run by tests/gui/test_theme_switch.py in its own process and home folder.

Both themes use colours that appear nowhere else, so an old colour in a style, palette or text is a widget
nobody restyled. The property ``shows_theme_colors`` marks a widget that shows a theme's colours on purpose."""
import gc
import os
import sys
import tempfile
import time
import traceback
from types import SimpleNamespace

import shiboken6
from PySide6.QtCore import QPointF
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import (QApplication, QDialog, QGraphicsView, QLabel, QMessageBox, QTextBrowser, QTextEdit,
                               QWidget)

import main

sys.argv = sys.argv[:1]
WEB_PAGES = ("essays",)                       # needs a web engine
problems = []
QMessageBox.critical = lambda *a, **k: problems.append(f"error box: {a[1:]}")
ROLES = [getattr(QPalette.ColorRole, name) for name in ("Window", "WindowText", "Base", "Text", "Button", "ButtonText")]


def sentinel(tag, keys):
    """A theme with one unique colour per key: ``#<tag><number>``."""
    return {key: f"#{tag}{index:02x}" for index, key in enumerate(keys, 1)}


def pump(app, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(.005)


def path_of(widget):
    names, step = [], widget
    while step is not None and len(names) < 5:
        names.append(type(step).__name__ + (f"#{step.objectName()}" if step.objectName() else ""))
        step = step.parentWidget()
    text = widget.text()[:30] if hasattr(widget, "text") and callable(widget.text) and not isinstance(widget, QTextEdit) else ""
    return " < ".join(names) + (f" {text!r}" if text else "")


def stale(app, tag):
    needle = f"#{tag}"
    for widget in app.allWidgets():
        if not shiboken6.isValid(widget) or widget.property("shows_theme_colors"):
            continue
        parent = widget.parentWidget()
        if parent is not None and any(p.property("shows_theme_colors") for p in ancestors(widget)):
            continue
        found = []
        if needle in QWidget.styleSheet(widget).lower():
            found.append("style")
        if any(QWidget.palette(widget).color(role).name().startswith(needle) for role in ROLES):
            found.append("palette")
        if isinstance(widget, QLabel) and needle in widget.text().lower():
            found.append("text")
        if isinstance(widget, (QTextBrowser, QTextEdit)) and needle in (
                widget.toHtml() + widget.document().defaultStyleSheet()).lower():
            found.append("html")
        if isinstance(widget, QGraphicsView) and widget.backgroundBrush().color().name().startswith(needle):
            found.append("canvas")
        held = {name for name, value in vars(widget).items()
                if name != "colors" and isinstance(value, dict) and str(value.get("bg_main", "")).startswith(needle)}
        if held:
            found.append("keeps " + ",".join(sorted(held)))
        if found:
            yield f"{'/'.join(found)}: {path_of(widget)}"


def ancestors(widget):
    step = widget.parentWidget()
    while step is not None:
        yield step
        step = step.parentWidget()


def open_dialogs(window):
    """(name, function) for each dialog and card that can stay open while the theme changes."""
    ctx, dm = window.app_context, window.dialog_manager
    theme, board = window.theme_manager.get_theme(), window.dock_manager.get_inner_widgets("workspaces")[0]
    from core.models.ontology_model import EntityModel
    match = {"doc_name": "a.pdf", "text": "Some words.", "page": 0}
    note = {"annot_id": "1", "subject": "Quote", "content": "Note", "page_num": 0, "pdf_path": "/a.pdf", "color": (1, .8, 0), "is_ai": False}
    D, C, R = "gui.components.dialogs.", "gui.components.", "gui.docks.unified_research.components."
    entity = EntityModel(id="e", entity_type="entity.person_org", properties={"name": "Ada"})
    rows = [
        (D + "about_dialog.AboutDialog", ctx, window), (D + "about_dialog.DiagnosticsDialog", ctx, window),
        (D + "tag_relatives_dialog.AIResultsDialog", "Related", [match], ctx, window),
        (D + "workspace_dialogs.OutlineDialog", "text", board, window),
        (D + "workspace_dialogs.WeakpointsDialog", "text", board, window),
        (D + "workspace_dialogs.DeclutterSettingsDialog", window),
        (D + "workspace_dialogs.ColorOrganizerDialog", ["/a.pdf"], [{"name": "t"}], {}, {}, window),
        (D + "workspace_dialogs.ContextFilterDialog", ctx.project_manager, [], window),
        (D + "workspace_review_dialog.WorkspaceReviewDialog", '{"nodes": [], "edges": []}', theme, window),
        (D + "quick_note_dialog.QuickNoteDialog", SimpleNamespace(info={}), "1", 0, "/a.pdf", theme, window),
        (D + "metadata_request_dialog.MetadataRequestDialog", "/a.pdf", "c", ["title"], None, None, theme, window),
        (D + "processing_import_dialog.ProcessingImportDialog", "balanced", window, ctx),
        (D + "prompt_editor_dialog.PromptEditorDialog", window.prompt_manager, window, ctx),
        (D + "source_metrics_dialog.SourceMetricsDialog", "/a.pdf", ctx.source_evaluation_service, theme, None, window),
        (D + "entity_editor_dialog.EntityEditorDialog", entity, theme, window),
        (D + "settings_dialog.GlobalSettingsDialog", ctx, window),
        (D + "tag_manager_dialog.TagManagerDialog", window),
        (D + "intelligence_review_dialog.IntelligenceReviewDialog", ctx, window),
        (D + "artifact_inspector_dialog.ArtifactInspectorDialog", ctx, window),
        (D + "source_processing_dialog.SourceProcessingDialog", ctx, window),
        (D + "missing_files_dialog.MissingFilesDialog", ctx, window),
        (D + "workspace_entity_picker.WorkspaceEntityPicker", ctx, window),
        (D + "workspace_inbox_dialog.WorkspaceInboxDialog", ctx, window),
        (C + "methodology.library_dialog.MethodologyLibraryDialog", ctx, window),
        (C + "plugin_manager_dialog.PluginManagerDialog", window.core, window),
        (C + "todo_plan_dialog.StartPlanDialog", ctx, window),
        ("gui.workspace.board_health_dialog.BoardHealthDialog", board, window),
        ("gui.help.help_center_dialog.HelpCenterDialog", ctx, window),
        ("gui.help.welcome_center.WelcomeCenter", ctx, window),
        ("gui.workspace.workspace_widgets.EntityRefsDialog", "Ada", "e", ctx.bus, window),
        ("gui.docks.dictionary_dock.AddWordDialog", theme, window),
        ("gui.theme.theme.CustomThemeDialog", theme, "Edit", window),
        (R + "context_filter_dialog.ContextFilterDialog", ctx.project_manager, [], [], "OR", theme, window),
        (R + "manifest_bubble.ProjectBriefDialog", ctx.project_manager, theme, window),
        (R + "rag_context_viewer.RagContextViewerDialog", {"candidates": [match]}, theme, ctx, window),
    ]
    cards = [
        (C + "sentence_role_setup_card.SentenceRoleSetupCard", ctx, theme, window),
        (C + "universal_overlay.UniversalInternalOverlay", ctx, theme, window),
        (C + "csv_preview_viewer.CsvPreviewViewer", ctx, window), (C + "link_preview_card.LinkPreviewCard", window),
        (C + "reflowable_text_viewer.ReflowableTextViewer", ctx, window), (C + "image_viewer.ImageViewer", ctx, window),
        (C + "video_player.VideoPlayer", ctx, window),
    ]
    chat = [
        (R + "chat_streamer.ChatMessageWidget", "AI", theme, False, ctx),
        (R + "chat_streamer.ChatMessageWidget", "You", theme, True, ctx),
        (R + "dynamic_card_grid.DynamicCardGridWidget", {"cards": [{"title": "A", "text": "b"}]}, theme),
        (R + "dynamic_data_table.DynamicDataTableWidget", {"headers": ["A"], "rows": [["b"]]}, theme),
        (R + "dynamic_inputs.DynamicInputWidget", [{"key": "a", "type": "text", "label": "A"}], theme),
        (R + "dynamic_outlines.UniversalOutlineWidget", "T", {"a": ["b"], "c": "d"}, theme),
        (R + "item_selector_widget.ItemSelectorWidget", "s", ["a", "b"], "Pick", "Go", "", "", theme),
        (R + "manifest_bubble.ManifestUpdateWidget", {"goal": "x"}, theme),
        (R + "manifest_bubble.ManifestUpdateStatusWidget", "ok", "Done", "more", theme),
        (R + "user_input_form.UserInputFormWidget", "s", [{"key": "a", "label": "A"}], theme),
        (R + "note_bubble.NoteBubbleWidget", "a.pdf", "quote", "note", theme),
        (R + "universal_search_components.ReusableCitationCard", "a.pdf", "text", .5, {}, theme),
        (R + "universal_search_components.ReusableTermCard", "term", "why", None, theme),
    ]

    def make(path, args):
        module, name = path.rsplit(".", 1)
        return getattr(__import__(module, fromlist=[name]), name)(*args)

    def in_chat(path, args):
        window.dock_manager.get_instances("research")[0].tabs[0].receive_ai_widget(make(path, args))

    def board_card():
        from gui.workspace.workspace_items import Node
        board.add_node(Node("card", "Quote", "Note", "#334455", node_type_registry=board.workspace_node_types), QPointF())

    opened = {"theme manager": window.open_theme_manager, "board card": board_card,
              "note card": lambda: window.dock_manager.get_inner_widgets("notes")[0].layout().addWidget(
                  make("gui.docks.notes_dock.NoteBubble", (window.dock_manager.get_inner_widgets("notes")[0], note)))}
    opened.update({row[0]: lambda row=row: dm.show_instance(make(row[0], row[1:])) for row in rows})
    opened.update({row[0]: lambda row=row: make(row[0], row[1:]).show() for row in cards})
    opened.update({f"{row[0]} {i}": lambda row=row: in_chat(row[0], row[1:]) for i, row in enumerate(chat)})
    return opened


def check(app, window):
    manager = window.theme_manager
    keys = list(manager.get_theme())
    for name, tag in (("Probe A", "a1b2"), ("Probe B", "c3d4")):
        manager.save_user_theme(name, sentinel(tag, keys))
    manager.set_theme("Probe A")
    window.core.project_manager.create_project(os.path.join(tempfile.mkdtemp(), "Demo.pdfproj"))
    pump(app, .3)
    for dock_id in window.dock_manager.registry:
        if dock_id not in WEB_PAGES:
            window.dock_manager.spawn(dock_id)
            pump(app, .1)
    for name, build in open_dialogs(window).items():
        try:
            build()
            pump(app, .1)
        except Exception:
            problems.append(f"{name} did not open: {traceback.format_exc()}")
    manager.set_theme("Probe B")
    pump(app, .5)
    gc.collect()                 # widgets already closed are not a finding
    problems.extend(sorted(set(stale(app, "a1b2"))))


def run(app):
    from gui.main_window import MainWindow
    window = next(widget for widget in app.topLevelWidgets() if isinstance(widget, MainWindow))
    pump(app, .6)
    check(app, window)
    for widget in app.topLevelWidgets():
        if isinstance(widget, QDialog):
            widget.close()
    window.project_manager.dirty_docs.clear()      # else closing asks whether to save
    window.close()
    pump(app, .1)
    print("\n".join(problems) or "PASSED", flush=True)
    return 1 if problems else 0


if __name__ == "__main__":
    QApplication.exec = lambda *_: run(QApplication.instance())
    sys.exit(main.run_app())

# gui/components/workspace_view_helpers.py
from PySide6.QtWidgets import QMenu
from core.utils.workspace_utils import build_pdf_display_name
from core.events.event_bus import EventBus
from core.events.domains.workspace_events import WorkspaceEvent, WorkspaceEventPayload, WorkspaceIntent, WorkspacePayload


def _inject_workspace_plugin_items(menu: QMenu, view, context_type: str) -> None:
    """Append plugin-contributed workspace context menu items via ActionRegistry."""
    app_context = getattr(view, "_ctx", None)
    action_registry = getattr(app_context, "action_registry", None)
    if not action_registry:
        return

    bus = EventBus.get_instance()
    ws_id = getattr(view, "current_workspace_id", 0) or 0
    sel_nodes = [n.node_id for n in view._selected_nodes()] if hasattr(view, "_selected_nodes") else []

    mount_key = f"context_menu:workspace:{context_type}"
    specs = list(action_registry.iter_mount(mount_key))
    if not specs:
        return

    menu.addSeparator()
    from gui.registry.context_menu_registry import ContextMenuContext
    ctx = ContextMenuContext(
        context_type=f"workspace:{context_type}",
        selected_ids=sel_nodes,
        payload={"workspace_id": ws_id, "app_context": app_context, "parent": view},
        event_bus=bus,
    )
    for spec in specs:
        if spec.separator_before:
            menu.addSeparator()
        label = f"{spec.icon} {spec.label}".strip() if spec.icon else spec.label
        action = menu.addAction(label)
        if spec.tooltip:
            action.setToolTip(spec.tooltip)
        if spec.enabled_predicate:
            try:
                action.setEnabled(bool(spec.enabled_predicate()))
            except Exception:
                pass
        if spec.callback:
            action.triggered.connect(lambda checked=False, cb=spec.callback, c=ctx: cb(c))

def workspace_toolbar_stylesheet(theme):
    return f"""
        QFrame#WorkspaceToolbar {{ background-color: {theme['bg_panel']}; border: 1px solid {theme['border']}; border-radius: 8px; }}
        QLabel {{ color: {theme['text_main']}; font-weight: bold; }}
        QComboBox {{ background-color: {theme['bg_input']}; color: {theme['text_main']}; border: 1px solid {theme['border']}; padding: 2px 4px; border-radius: 4px; font-weight: bold; }}
        QComboBox QAbstractItemView {{ background-color: {theme['bg_panel']}; color: {theme['text_main']}; }}
        QComboBox QAbstractItemView::item {{ background-color: {theme['bg_panel']}; color: {theme['text_main']}; padding: 4px; }}
        QComboBox QAbstractItemView::item:selected {{ background-color: {theme['accent']}; color: #ffffff; }}
        QPushButton {{ background-color: {theme['accent']}; color: #ffffff; border: none; padding: 6px 12px; border-radius: 4px; font-weight: bold; }}
        QPushButton:hover {{ background-color: {theme['accent_hover']}; }}
        QPushButton::menu-indicator {{ image: none; }}
        QLabel#CollapsingIcon {{ background-color: {theme['accent']}; color: #ffffff; padding: 6px 12px; border-radius: 4px; font-weight: bold; }}
        QCheckBox {{ color: {theme['text_main']}; font-weight: bold; background: transparent; }}
        QSlider::groove:horizontal {{ height: 4px; background: {theme['border']}; border-radius: 2px; }}
        QSlider::handle:horizontal {{ background: {theme['accent']}; width: 12px; height: 12px; margin: -4px 0; border-radius: 6px; }}
        QMenu {{ background-color: {theme['bg_panel']}; color: {theme['text_main']}; border: 1px solid {theme['border']}; font-weight: bold; padding: 5px; }}
        QMenu::item {{ padding: 6px 20px 6px 20px; border-radius: 4px; }}
        QMenu::item:selected {{ background-color: {theme['accent']}; color: #ffffff; }}
    """


def populate_pdf_filter_combo(filter_combo, pdfs, checked_data):
    filter_combo.clear()
    filter_combo.addItem("All PDFs", "ALL", checked=("ALL" in checked_data))
    for pdf in pdfs:
        if hasattr(pdf, "properties"):
            if (getattr(pdf, "state", {}) or {}).get("is_removed"):
                continue
            path = pdf.properties.get("path") or pdf.origin_id
            label = pdf.properties.get("title") or build_pdf_display_name(path)
            data = pdf.id
        else:
            path = pdf
            label = build_pdf_display_name(path)
            data = path
        filter_combo.addItem(label, data, checked=(data in checked_data or path in checked_data))


def populate_tag_filter_combo(tag_filter_combo, tags, checked_data):
    tag_filter_combo.clear()
    tag_filter_combo.addItem("All Tags", "ALL_TAGS", checked=("ALL_TAGS" in checked_data))
    for tag in tags:
        tag_name = tag.get("name")
        if tag_name:
            tag_filter_combo.addItem(tag_name, tag_name, checked=(tag_name in checked_data))


def build_selected_nodes_context_menu(view, parent_widget, selected_nodes):
    menu = QMenu(parent_widget)
    remove_action = menu.addAction("🗑️ Remove Selected from Workspace")
    delete_action = menu.addAction("Manage selected project notes…")
    color_action = menu.addAction("🎨 Change Color for Selected Nodes")
    manage_tags_action = menu.addAction("🏷️ Manage Tags for Selected Nodes")
    declutter_action = menu.addAction("🧹 Declutter Selected Nodes")

    remove_action.triggered.connect(view.delete_selected_nodes)
    menu.addSeparator()
    menu.addMenu(build_ai_menu(view, menu))
    _inject_workspace_plugin_items(menu, view, "selection")

    return menu, delete_action, color_action, manage_tags_action, declutter_action


def build_node_context_menu(view, parent_widget, node, selected_nodes, connect_source):
    menu = QMenu(parent_widget)
    edit_action = menu.addAction("✏️ Edit Note Text")
    color_action = menu.addAction("🎨 Change Color")
    manage_tags_action = menu.addAction("🏷️ Manage Tags")
    cite_action = menu.addAction("📋 Copy In-Text Citation")
    connect_action = menu.addAction("🔗 Connect to Selected Node") if connect_source else None
    from gui.workspace import source_jump
    source_jump.add_menu_items(menu, view, node)

    # Source node: filter workspace to connected nodes + view metrics
    if getattr(node, "entity_type", "") == "entity.source":
        menu.addSeparator()
        _all_source_ids = [
            n.node_id for n in selected_nodes
            if getattr(n, "entity_type", "") == "entity.source"
        ] or [node.node_id]
        filter_source_action = menu.addAction("🔎 Filter Workspace by Source")
        filter_source_action.triggered.connect(
            lambda: view.bus.workspace_action_requested.emit(
                WorkspaceIntent.SOURCE_FILTER,
                WorkspacePayload(node_ids=_all_source_ids),
            )
        )
        metrics_action = menu.addAction("📊 View Source Metrics")
        _node_pdf = getattr(node, "pdf_path", None) or (node.entity_properties or {}).get("path")
        if _node_pdf:
            metrics_action.triggered.connect(
                lambda checked=False, p=_node_pdf, v=view: _open_source_metrics_for_node(p, v)
            )
        else:
            metrics_action.setEnabled(False)
        menu.addSeparator()

    _add_claim_todo_menu(menu, view, node)
    from gui.workspace.mention_expansion import add_menu_items as add_mention_items
    add_mention_items(menu, view, node)
    from gui.workspace.board_sources import add_menu_items as add_source_items
    add_source_items(menu, view, node)
    from gui.workspace import argument_focus, board_health_dialog, evidence_finder, section_outline
    for add_items in (evidence_finder.add_menu_items, argument_focus.add_menu_items, section_outline.add_menu_items, board_health_dialog.add_menu_items):
        add_items(menu, view, node)
    remove_action = menu.addAction("🗑️ Remove Selected from Workspace")
    delete_highlight_action = menu.addAction("Manage source note / refresh workspace copy…") if node.highlight_id else None
    declutter_action = menu.addAction("🧹 Declutter Selected Node")

    remove_action.triggered.connect(view.delete_selected_nodes)
    menu.addSeparator()
    menu.addMenu(build_ai_menu(view, menu))
    _inject_workspace_plugin_items(menu, view, "node")

    return menu, edit_action, color_action, manage_tags_action, cite_action, connect_action, delete_highlight_action, declutter_action


def _add_claim_todo_menu(menu, view, node):
    """☐ Add to To-do ▸ presets: the claim goes under Evidence to find with the preset's sub-steps."""
    ctx = getattr(view, "_ctx", None)
    text = (getattr(node, "note", "") or getattr(node, "quote", "") or "").strip()
    if getattr(ctx, "todo_service", None) is None or not text or getattr(node, "entity_type", "") == "entity.source":
        return
    from gui.components.todo_add import add_to_todo
    from gui.components.todo_requests import claim_preset_labels, claim_request

    def request(preset):
        return claim_request(getattr(node, "node_id", "") or "", text, preset=preset,
                             path=getattr(node, "pdf_path", "") or "", source_id=getattr(node, "source_id", "") or "",
                             page=getattr(node, "page_num", None))

    sub = menu.addMenu("☐ Add to To-do")
    sub.setToolTip("Keep this claim under Evidence to find, with steps for the kind of evidence you want.")
    for preset in claim_preset_labels():
        sub.addAction(preset).triggered.connect(
            lambda _=False, p=preset: add_to_todo(ctx, request(p), parent=view))
    sub.addSeparator()
    sub.addAction("Choose group and note…").triggered.connect(
        lambda _=False: add_to_todo(ctx, request(""), interactive=True, parent=view))


def build_edge_context_menu(view, parent_widget, edge):
    menu = QMenu(parent_widget)
    details_action = menu.addAction("ⓘ Connection Details")
    menu.addSeparator()
    type_action = menu.addAction("✎ Edit Connection…")
    type_action.setToolTip("Type, strength, description and direction in one place.")
    attrs_action = menu.addAction("⚙️ Edit Connection Attributes")
    attrs_action.setVisible(False)  # same editor as above; kept for the returned tuple
    from gui.workspace import edge_style
    if edge_style.is_suggestion(edge):
        from gui.workspace.connection_editor import dismiss_suggestion, keep_suggestion
        menu.addSeparator()
        menu.addAction("✓ Keep Suggested Link").triggered.connect(lambda: keep_suggestion(view, edge))
        menu.addAction("✕ Dismiss Suggested Link").triggered.connect(lambda: dismiss_suggestion(view, edge))
        menu.addSeparator()
    edit_action = menu.addAction("✏️ Edit Connection Text")
    color_action = menu.addAction("🎨 Change Line Color")
    weight_action = menu.addAction("📏 Change Line Weight")
    del_action = menu.addAction("🗑️ Delete Connection")

    menu.addSeparator()
    menu.addMenu(build_ai_menu(view, menu))
    _inject_workspace_plugin_items(menu, view, "edge")

    return menu, details_action, type_action, attrs_action, edit_action, color_action, weight_action, del_action


def build_canvas_context_menu(view, parent_widget):
    menu = QMenu(parent_widget)
    declutter_action = menu.addAction("🧹 Declutter All Notes")

    # Add saved citation sources as workspace nodes
    add_source_action = menu.addAction("📌 Add Source from Library…")
    add_source_action.triggered.connect(lambda: _source_picker(view))

    analysis_menu = menu.addMenu("Related to Tag")

    pm = view._pm()
    current_tags = pm.get_all_tags() if pm else []
    if current_tags:
        for tag in current_tags:
            tag_name = tag.get("name")
            if tag_name:
                tag_sub = analysis_menu.addMenu(f"'{tag_name}'")
                tag_sub.addAction("🔍 Find Relatives").triggered.connect(lambda checked, t=tag_name: view.trigger_find_tag_relatives(t))
    else:
        analysis_menu.addAction("No tags created yet").setEnabled(False)

    menu.addSeparator()
    menu.addMenu(build_ai_menu(view, menu))
    _inject_workspace_plugin_items(menu, view, "canvas")
    return menu, declutter_action


def _open_source_metrics_for_node(pdf_path: str, view) -> None:
    """Open the SourceMetricsDialog for a workspace source node."""
    ctx = getattr(view, "_ctx", None)
    eval_svc = getattr(ctx, "source_evaluation_service", None)
    if not eval_svc:
        return

    from core.events.domains.evaluation_events import (
        SourceEvalEvent, SourceEvalIntent, SourceEvalPayload,
    )
    from gui.components.dialogs.source_metrics_dialog import SourceMetricsDialog

    def _get_theme():
        tm = getattr(ctx, "theme_manager", None)
        try:
            return tm.get_theme() if tm else None
        except Exception:
            return None

    score = eval_svc.get_score_for_path(pdf_path)
    ledger = eval_svc.get_ledger_for_path(pdf_path)

    if score is not None and ledger is not None:
        dlg = SourceMetricsDialog(score, ledger, pdf_path, theme=_get_theme(), parent=view)
        from gui.managers.dialog_manager import get_for_widget
        dm = get_for_widget(view)
        if dm:
            dm.show_instance(dlg)
        else:
            dlg.show()
        return

    bus = EventBus.get_instance()
    bus.source_eval_action_requested.emit(
        SourceEvalIntent.RUN_EVALUATION,
        SourceEvalPayload(pdf_path=pdf_path),
    )
    bus.status_message_requested.emit("Evaluating source… please wait.", 4000)

    def _on_complete(event, payload):
        if event == SourceEvalEvent.EVALUATION_COMPLETE and getattr(payload, "pdf_path", "") == pdf_path:
            bus.source_eval_state_changed.disconnect(_on_complete)
            if payload.score is not None:
                dlg = SourceMetricsDialog(
                    payload.score, payload.ledger, pdf_path,
                    is_retracted=payload.is_retracted,
                    needs_manual_review=payload.needs_manual_review,
                    theme=_get_theme(),
                    parent=view,
                )
                from gui.managers.dialog_manager import get_for_widget
                _dm = get_for_widget(view)
                if _dm:
                    _dm.show_instance(dlg)
                else:
                    dlg.show()

    bus.source_eval_state_changed.connect(_on_complete)


def build_ai_menu(view, parent_menu):
    """The 🤖 submenu in every right-click menu: the registered generative tools (``ai_tools``)."""
    from gui.workspace import ai_tools
    return ai_tools.build_menu(view, parent_menu)


def _source_picker(view):
    from gui.workspace.source_picker import open_source_picker
    return open_source_picker(view)

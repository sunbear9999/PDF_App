"""Official Papyrus example for local stock tracking and SEC research."""

from core.help.models import HelpTopic
from core.ontology.registry import EntityBlueprint, RelationBlueprint, RelationTrait
from core.plugins.action_spec import ActionSpec
from core.plugins.extension_registry import CommandSpec, DockSpec
from core.registries.workspace_registry import WorkspaceNodeTypeDefinition

from .repository import register_tables

DOCK = "stock_portfolio"
PLUGIN = "stock_research"
STEPS = ["Review the latest 10-Q and 8-K", "Check debt and dilution", "Update the thesis"]
ACTIONS = {
    "refresh_quote": ("Refresh Stock Quote", "refresh_selected", "Refresh the selected instrument."),
    "import_edgar": ("Open SEC Filings", "filings", "Review or backfill filings for the selected instrument."),
    "add_to_todo_queue": ("Add Stock Earnings Triage", "todo", "Send the selected instrument to To-do."),
    "add_position": ("Add Stock Position…", "add_stock", "Add a new holding or watch position."),
    "add_tickers": ("Add Tickers in Bulk", "add_bulk", "Add confirmed tickers to the watchlist."),
    "refresh_visible": ("Refresh Visible Stock Quotes", "refresh_visible", "Refresh positions in the current filter."),
    "refresh_all": ("Refresh All Stock Quotes", "refresh_all", "Refresh all unique instruments."),
    "facts": ("Open SEC Company Facts", "facts", "Load SEC XBRL metrics in the Data Dock."),
    "extract_filing_signals": ("Extract Filing Signals", "extract_filings", "Reparse archived or ticker-tagged filings."),
}
EDGES = {
    "supplies": "Supplies", "competes_with": "Competes with", "supports_thesis": "Supports thesis",
    "contradicts_thesis": "Contradicts thesis", "filing_evidence": "Filing evidence",
}


class Plugin:
    plugin_id = PLUGIN
    name = "Stock Research & Portfolio"
    version = "1.1.0"
    dependencies = []
    requires_internet = True
    network_hosts = ["api.twelvedata.com", "www.sec.gov", "data.sec.gov"]
    settings_schema = [
        {"key": "twelve_data_key", "label": "Twelve Data API key", "type": "password",
         "description": "Required for live stock quotes. Create a Twelve Data account, verify your email, sign in, "
                        "and paste the API key from your dashboard. Enable internet access below.",
         "links": [("Get a Twelve Data API key", "https://twelvedata.com/apikey"),
                   ("Account setup instructions", "https://support.twelvedata.com/en/articles/5544963-how-do-i-create-a-twelve-data-account")]},
        {"key": "sec_user_agent", "label": "SEC User-Agent", "type": "text",
         "placeholder": "Jane Research jane@example.com",
         "description": "Required for SEC imports and Company Facts. Enter your name or organization and an email "
                        "address you control so the SEC can contact you. Public EDGAR uses this contact header.",
         "links": [("SEC User-Agent and fair access guidance",
                    "https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data")]},
        {"key": "quote_ttl_seconds", "label": "Quote cache lifetime (seconds)", "type": "int", "min": 1, "default": 300},
    ]

    def __init__(self):
        self.api = None
        self.controller = None
        self.context = None

    def on_load(self, api):
        from .ui.controller import Controller

        self.api = api
        self.controller = Controller(api)
        register_tables(api.db)
        self._register_extraction(api)
        api.on_project_open(self.on_project_open)
        api.on_project_close(self.on_project_close)
        api.subscribe("workspace_saved", self.controller.request_snapshot)
        api.subscribe("workspace_changed", self.controller.request_snapshot)
        api.subscribe("source_added", self.controller.on_source_added)
        api.subscribe("tag_action_requested", self.controller.on_tag_action)
        self._register_node(api)
        self._register_todo(api)
        self._register_help(api)
        if api.db.project_token() is not None:
            self.on_project_open("")

    def _register_extraction(self, api):
        from .backend.extraction.projection import EXCERPT, SIGNAL, FilingEntities
        from .backend.extraction.source_parser import parse_document
        from .backend.extraction.storage import PARSER_VERSION, register_tables as register_extraction_tables

        register_extraction_tables(api.db)
        api.register_source_parser("sec_html", PARSER_VERSION, parse_document)
        api.intelligence.register_artifact_type(EXCERPT, {"label": "Filing excerpt", "reading_list_passage": True})
        api.intelligence.register_artifact_type(SIGNAL, {"label": "Filing signal"})
        api.intelligence.register_entity_extractor(FilingEntities(self.controller.filing_ui.eligible))
        api.register_service("stock_research.filing_extraction", self._current_extraction)

    def _current_extraction(self):
        """Get the current project-bound filing extraction service."""
        service = self.controller.service
        return service.extraction if service else None

    def on_settings_changed(self):
        if self.api.db.project_token() is not None:
            self.controller.opened()

    def _register_node(self, api):
        from core.plugins.active_controller import ActiveController
        from .ui.card import StockCard
        from .ui.controller import ENTITY, NODE_TYPE

        owner = self

        class PositionNode(ActiveController):
            tick_interval_ms = 60_000

            def set_ui_context(self, app_context):
                owner.context = app_context

            def tick(self):
                if owner.controller.service and owner.controller.rows:
                    owner.controller.request_snapshot()

            def get_custom_ui(self, node_data):
                node_id = node_data.get("position_node_id")
                if node_id:
                    return StockCard(owner.controller, node_id, owner._dialog_host)
                return None

        api.ontology.register_entity(EntityBlueprint(
            ENTITY, "Stock Position", "A stock holding or watch position.", plugin_id=PLUGIN))
        api.workspace_node_types.register(WorkspaceNodeTypeDefinition(
            NODE_TYPE, "Stock Position", "Local portfolio data and source-linked research.",
            base_type_id="workspace.node.text", action_ids=["node.color", "node.connect"], plugin_id=PLUGIN))
        api.register_active_node(ENTITY, PositionNode)

    def _register_todo(self, api):
        api.todo.register_kind("stock_research.triage", "Stock Earnings Triage", container=True)
        api.todo.register_kind("stock_research.filing", "SEC Filing")
        api.todo.register_template({
            "id": "earnings_triage", "name": "Earnings Triage",
            "blanks": [{"key": "ticker", "label": "Ticker"}],
            "root": "Earnings Triage for {ticker}",
            "items": [{"title": step, "tags": ["{ticker}"]} for step in STEPS],
        })

    def _register_help(self, api):
        api.help_registry.register(HelpTopic(
            id="plugin.stock_research", title="Stock Research & Portfolio",
            category="Plugins", plugin_id=PLUGIN, keywords=["stocks", "SEC", "portfolio", "EDGAR"],
            summary="Track stock positions and browse source-linked SEC research.", namespace="plugin", body=(
                "Open **Stock Research & Portfolio** from the tool menu, or right-click a workspace canvas and choose "
                "**Add Stock Position**. Confirm the ticker and exchange. For a holding, enter the shares, actual "
                "purchase date, price per share and fees. **Use latest quote** can fill in a fresh market price. "
                "**Add Tickers (Bulk)** creates watch positions.\n\n"
                "In **Tools → Plugin Manager → Stock Research & Portfolio → Settings**, use the setup links to get "
                "a Twelve Data API key, supply your SEC contact header, and allow internet access. "
                "Without a quote key the provider is "
                "labeled mock/offline and portfolio valuations are withheld.\n\n"
                "Open **Filings** to review and backfill EDGAR sources. Imported filings carry ticker and form "
                "tags. Price charts link filing markers to sources. **Earnings Triage** sends a checklist and unread "
                "filings to To-do. **SEC Facts** opens a source-linked XBRL table in Data Dock. "
                "**Extract Filing Signals** reparses local raw filings and ticker-tagged documents. "
                "The Filings window can send extracted financial tables and footnote links to Data Dock."
            ),
        ))

    def register_gui_extensions(self, registry):
        registry.add_dock(DockSpec(DOCK, self.name, menu_name=self.name, factory=self._make_dock, plugin_id=PLUGIN))
        for key, (label, method, tooltip) in ACTIONS.items():
            callback = self._callback(method)
            action_id = f"stock.{key}"
            mounts = ["command_palette"]
            if key == "add_position":
                mounts += ["context_menu:workspace:canvas"]
            registry.add_action(ActionSpec(action_id, label, tooltip=tooltip, callback=callback,
                                           mounts=mounts, plugin_id=PLUGIN, parameter_schema=_parameters(key)))
            registry.add_command(CommandSpec(action_id, label, tooltip, callback, plugin_id=PLUGIN))
            self.api.register_shortcut(key, label, callback, "", tooltip)
        self.api.register_shortcut("price_chart", "Open Stock Price Chart", self._callback("chart_selected"))
        self.api.register_shortcut("focus_position", "Focus Selected Stock Position", self._callback("_focus"))

    def _callback(self, method):
        def run(ctx=None):
            if isinstance(ctx, dict):
                return self._invoke(method, ctx)
            if ctx is not None and method == "add_stock":
                self.context = ctx.payload.get("app_context") or self.context
                from .ui.dialogs import AddDialog
                dialog = AddDialog(self.controller, ctx.payload.get("parent"), ctx.payload.get("workspace_id"))
                self.controller.track_dialog(self.context.dialog_manager, dialog)
                return
            if self.context is None:
                self.controller.notify("Open the Stock Research & Portfolio dock to use this action.", "dock")
                return
            dock = self.context.dock_manager.spawn(DOCK).widget()
            getattr(dock, method)()

        return run

    def _invoke(self, method, params):
        if method == "extract_filings" and params.get("source_ids"):
            return self.controller.filing_ui.reparse(params["source_ids"])
        row = self.controller.row(params.get("node_id"))
        if row is None:
            raise ValueError("Select a stock position from the current project.")
        if method == "refresh_selected":
            return self.controller.refresh([row])
        if method == "todo":
            return self.controller.todo(row)
        if method == "extract_filings":
            return self.controller.filing_ui.reparse_row(row)
        if method != "filings":
            raise ValueError("This action uses the portfolio controls.")
        lo, hi = params.get("start_year"), params.get("end_year")
        if (lo is None) != (hi is None) or (lo is not None and not 1994 <= lo <= hi <= 9999):
            raise ValueError("Provide a valid start and end year for backfill.")
        return self.controller.backfill(row, (lo, hi) if lo is not None else None, params.get("forms", ()))

    def _make_dock(self, app_context):
        from .ui.dock import PortfolioDock

        self.context = app_context
        app_context.plugin_stock_research = self.controller
        dock = PortfolioDock(app_context)
        self.api.ui_targets.register_widget("stock.portfolio", dock, "plugin.stock_research")
        return dock

    def _dialog_host(self):
        if self.context is not None:
            manager = self.context.dialog_manager
            docks = self.context.dock_manager.get_instances(DOCK)
            if not docks:
                docks = self.context.dock_manager.get_instances("workspaces")
            return manager, docks[0] if docks else None
        return None, None

    def on_project_open(self, _path):
        self.controller.opened()

    def on_project_close(self):
        self.controller.closed()

    def on_unload(self):
        if self.api is not None:
            self.api.ui_targets.unregister("stock.portfolio")
        if self.controller is not None:
            self.controller.enabled = False
            self.controller.closed()
        if self.context is not None and getattr(self.context, "plugin_stock_research", None) is self.controller:
            del self.context.plugin_stock_research
        self.context = None

    def register_ontology_types(self, registry):
        for key, label in EDGES.items():
            traits = [RelationTrait.EVIDENTIARY] if key == "filing_evidence" else [RelationTrait.SEMANTIC]
            registry.register_relation(RelationBlueprint(
                f"relation.stock.{key}", label, traits=traits, plugin_id=PLUGIN))

    def on_register(self, api):
        pass

    def register_blueprints(self, registry):
        pass

    def register_workspace_tools(self, registry):
        pass

    def get_dock_spec(self):
        return None


def _parameters(key):
    if key == "extract_filing_signals":
        return {"type": "object", "properties": {"node_id": {"type": "string"},
                "source_ids": {"type": "array", "items": {"type": "string"}}},
                "anyOf": [{"required": ["node_id"]}, {"required": ["source_ids"]}]}
    if key not in {"refresh_quote", "import_edgar", "add_to_todo_queue"}:
        return {}
    properties = {"node_id": {"type": "string"}}
    if key == "import_edgar":
        properties.update(start_year={"type": "integer"}, end_year={"type": "integer"},
                          forms={"type": "array", "items": {"type": "string"}})
    return {"type": "object", "properties": properties, "required": ["node_id"],
            "additionalProperties": False}

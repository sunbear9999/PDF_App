# gui/docks/slideshow_dock.py
import os
import json
from PySide6.QtWidgets import QWidget, QVBoxLayout, QLabel, QStackedWidget
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWebEngineCore import QWebEngineSettings
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtCore import QUrl, Qt, QObject, Slot

from core.services.notifications import notify
from core.utils import app_paths
from core.utils.file_ops import atomic_replace
from gui.docks.opendeck_web import DeckPage, shared_profile

TEMPLATES_FILE = "opendeck_templates.json"


def templates_file() -> str:
    path = os.path.join(app_paths.user_data_dir(), TEMPLATES_FILE)
    app_paths.copy_once(app_paths.resource("papyrus_custom_templates.json"), path)
    return path


class PapyrusOpenDeckBridge(QObject):
    def __init__(self, project_manager, guard=None):
        super().__init__()
        self.project_manager = project_manager
        self._guard = guard

    @Slot()
    def allowOnlineImage(self):
        """The user clicked "Random photo (online)"."""
        if self._guard is not None:
            self._guard.allow_image()

    @Slot(str)
    def logToPython(self, message):
        print(f"[OpenDeck] {message}")

    @Slot(str)
    def saveCustomTemplate(self, template_json_str):
        """Called by JS when a user clicks 'Save & Use' in the template builder."""
        try:
            template_data = json.loads(template_json_str)
            
            # 1. Load existing templates
            existing_templates = []
            target = templates_file()
            if os.path.exists(target):
                with open(target, 'r', encoding='utf-8') as f:
                    try:
                        existing_templates = json.load(f)
                    except json.JSONDecodeError:
                        pass # File was empty or corrupted
            
            # 2. Add the new template to the list
            existing_templates.append(template_data)
            
            # 3. Save it back to the hard drive safely
            with open(target + ".tmp", 'w', encoding='utf-8') as f:
                json.dump(existing_templates, f, indent=4, ensure_ascii=False)
            atomic_replace(target + ".tmp", target)
                
            print(f"[OpenDeck] Successfully saved custom template: {template_data.get('name')}")
            
        except Exception as e:
            print(f"[OpenDeck Error] Failed to save custom template: {e}")
            notify(f"The slide template was not saved: {e}", "error", title="Slides")

    @Slot(str)
    def requestLLMSlideGeneration(self, prompt):
        print(f"LLM requested to build slide based on: {prompt}")


class SlideshowTab(QWidget):
    def __init__(self, project_manager, parent=None):
        super().__init__(parent)
        self.project_manager = project_manager
        
        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(0, 0, 0, 0)
        self.layout.setSpacing(0)

        self.stack = QStackedWidget()
        self.loading_label = QLabel("Loading OpenDeck Studio...")
        self.loading_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.stack.addWidget(self.loading_label)

        profile = shared_profile()
        self.web_view = QWebEngineView(self)
        self.custom_page = DeckPage(profile, self.web_view)
        self.web_view.setPage(self.custom_page)

        settings = self.web_view.settings()
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalStorageEnabled, True)
        self.bridge = PapyrusOpenDeckBridge(self.project_manager, profile.guard)
        self.channel = QWebChannel()
        self.channel.registerObject("papyrusBridge", self.bridge)
        self.web_view.page().setWebChannel(self.channel)
        self.stack.addWidget(self.web_view)
        self.layout.addWidget(self.stack)

        self.web_view.loadFinished.connect(self._on_load_finished)
        self._load_opendeck()

    def _load_opendeck(self):
        # Resolve path to opendeck index.html based on execution environment
        index_path = app_paths.resource("assets", "opendeck", "index.html")
        
        if os.path.exists(index_path):
            self.web_view.load(QUrl.fromLocalFile(index_path))
        else:
            self.loading_label.setText(f"Error: Could not find OpenDeck at:\n{index_path}\nMake sure the folder is placed in assets/opendeck/")
    def inject_llm_slide(self, slide_json_str):
        """Call this from Papyrus to force OpenDeck to add a slide."""
        js_code = f"window.papyrusAPI.addSlideFromLLM({slide_json_str});"
        self.web_view.page().runJavaScript(js_code)

    def get_current_presentation_state(self, callback):
        """Fetches the current deck so the LLM can read it."""
        self.web_view.page().runJavaScript("window.papyrusAPI.getCurrentDeck();", callback)

    def _on_load_finished(self, ok):
        """When OpenDeck finishes loading, push our saved templates into its memory."""
        if ok:
            # THIS IS THE MISSING LINE: Reveal the web view!
            self.stack.setCurrentWidget(self.web_view)
            
            # 1. Read the saved templates from the hard drive
            saved = templates_file()
            if os.path.exists(saved):
                try:
                    with open(saved, 'r', encoding='utf-8') as f:
                        templates_json = f.read()
                        
                    # 2. Inject them into OpenDeck's JavaScript
                    if templates_json.strip():
                        js_injection = f"if (window.papyrusAPI) {{ window.papyrusAPI.loadCustomTemplates({templates_json}); }}"
                        self.web_view.page().runJavaScript(js_injection)
                        print("[OpenDeck] Custom templates loaded into frontend.")
                except Exception as e:
                    print(f"[OpenDeck Error] Could not load templates on boot: {e}")

    def update_theme(self, theme):
        self.current_theme = theme
        
        if hasattr(self, 'loading_label'):
            self.loading_label.setStyleSheet(f"font-size: 16px; font-weight: bold; background: {theme['bg_main']}; color: {theme['text_main']};")
            
        if hasattr(self, 'web_view') and self.web_view.page():
            # Inject CSS to force OpenDeck's UI to respect the Papyrus theme
            # We explicitly target UI panels while avoiding styling the actual slides (.od-deck-shell)
            css_injection = f"""
            var style = document.getElementById('papyrus-theme-override');
            if (!style) {{
                style = document.createElement('style');
                style.id = 'papyrus-theme-override';
                document.head.appendChild(style);
            }}
            style.innerHTML = `
                /* Core Backgrounds */
                body, #landingView, #dashboardView, .sidebar-left, .sidebar-right, .preview-pane {{
                    background-color: {theme['bg_main']} !important;
                    background-image: none !important;
                }}
                /* Headers & Panels */
                .header, .inspector-pane__header, .viewport-guard__panel, .modal-content {{
                    background-color: {theme['bg_panel']} !important;
                    border-bottom-color: {theme['border']} !important;
                    border-color: {theme['border']} !important;
                }}
                /* Inputs & Cards */
                .project-card, .template-card, .inspector-card, input.prop-input, 
                select.prop-input, textarea.prop-input, .speaker-notes-input, .bg-slate-900 {{
                    background-color: {theme['bg_input']} !important;
                    border-color: {theme['border']} !important;
                    color: {theme['text_main']} !important;
                }}
                /* UI Text - Exclude slides */
                h1:not(.od-deck-shell h1), h2:not(.od-deck-shell h2), 
                p:not(.od-deck-shell p), span:not(.od-deck-shell span), .prop-label {{
                    color: {theme['text_main']} !important;
                }}
                /* Subtext */
                .text-slate-400, .text-slate-500, .prop-header {{
                    color: {theme.get('text_dim', '#888')} !important;
                }}
            `;
            // Attempt to update OpenDeck's internal accent variable if it supports it
            document.documentElement.style.setProperty('--accent-color', '{theme.get('accent', '#3B82F6')}');
            """
            self.web_view.page().runJavaScript(css_injection)
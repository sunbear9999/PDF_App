import json
import re
from PySide6.QtWidgets import QWidget, QVBoxLayout, QPushButton, QLabel, QFrame, QTextEdit
from PySide6.QtCore import Qt
from PySide6.QtGui import QCursor
from gui.icons import with_icon
from gui.theme.live_style import themed_style

class InteractiveListButton(QPushButton):
    """A beautiful button styled like a tag that triggers RAG searches when clicked."""
    def __init__(self, text, theme, parent=None):
        super().__init__(text, parent)
        themed_style(self, lambda t: f"""
            QPushButton {{
                background-color: {t.get('bg_panel', '#333')}; color: {t.get('accent', '#b366ff')};
                border: 1px solid {t.get('border', '#444')}; border-radius: 6px; padding: 6px 10px; 
                text-align: left; font-weight: bold;
            }}
            QPushButton:hover {{ background-color: {t.get('accent', '#b366ff')}; color: white; }}
        """, theme)
        self.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))

class UniversalOutlineWidget(QWidget):
    """Dynamically renders JSON dictionaries into an interactive GUI layout."""
    def __init__(self, title, json_data, theme, annot_manager=None, is_expanded=True, parent=None):
        super().__init__(parent)
        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(0, 0, 0, 8)
        self.layout.setSpacing(0)
        
        raw_text_fallback = ""
        parsed_dict = None
        
        # --- BULLETPROOF JSON PARSING ---
        if isinstance(json_data, str):
            raw_text_fallback = json_data.strip()
            
            # Clean common markdown artifacts
            clean_str = re.sub(r'^```json', '', raw_text_fallback, flags=re.MULTILINE)
            clean_str = re.sub(r'^```', '', clean_str, flags=re.MULTILINE).strip()
            
            # Attempt 1: Standard Parse with strict=False (handles unescaped newlines/tabs)
            try:
                parsed_dict = json.loads(clean_str, strict=False)
            except json.JSONDecodeError:
                # Attempt 2: Strip trailing commas
                clean_str = re.sub(r',\s*\}', '}', clean_str)
                clean_str = re.sub(r',\s*\]', ']', clean_str)
                try:
                    parsed_dict = json.loads(clean_str, strict=False)
                except json.JSONDecodeError:
                    # Attempt 3: Force close brackets (Repairs Truncation)
                    try:
                        parsed_dict = json.loads(clean_str + "}", strict=False)
                    except:
                        try:
                            parsed_dict = json.loads(clean_str + "]}", strict=False)
                        except:
                            parsed_dict = None # Give up, fallback to raw text view
        else:
            parsed_dict = json_data

        # The Toggle Button
        self.btn_toggle = with_icon(QPushButton(title), "expanded" if is_expanded else "collapsed")
        self.btn_toggle.setCheckable(True)
        self.btn_toggle.setChecked(not is_expanded)
        self.btn_toggle.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        themed_style(self.btn_toggle, lambda t: f"""
            QPushButton {{
                background-color: {t.get('bg_panel', '#333')}; color: {t.get('accent', '#b366ff')};
                border: 1px solid {t.get('border', '#444')}; border-radius: 6px;
                padding: 8px; font-weight: bold; text-align: left; font-size: 14px;
            }}
            QPushButton:hover {{ background-color: {t.get('bg_input', '#2b2b2b')}; }}
        """, theme)
        self.btn_toggle.clicked.connect(self._toggle)
        self.layout.addWidget(self.btn_toggle)
        
        # The Content Frame
        self.content_frame = QFrame()
        themed_style(self.content_frame, lambda t: f"QFrame {{ border-left: 2px solid {t.get('border', '#444')}; margin-left: 8px; padding-left: 8px; }}", theme)
        cf_layout = QVBoxLayout(self.content_frame)
        cf_layout.setContentsMargins(0, 8, 0, 8)
        self.layout.addWidget(self.content_frame)
        self.content_frame.setVisible(is_expanded)

        # --- RENDER LOGIC ---
        if parsed_dict and isinstance(parsed_dict, dict):
            for key, value in parsed_dict.items():
                if not value: continue
                lbl_title = QLabel(f"<b>{key.replace('_', ' ').title()}</b>")
                themed_style(lbl_title, lambda t: f"color: {t.get('text_main', '#fff')}; margin-top: 4px;", theme)
                cf_layout.addWidget(lbl_title)

                if isinstance(value, str):
                    lbl_text = QLabel(value)
                    lbl_text.setWordWrap(True)
                    themed_style(lbl_text, lambda t: f"color: {t.get('text_muted', '#aaa')};", theme)
                    cf_layout.addWidget(lbl_text)
                    
                elif isinstance(value, list) and all(isinstance(i, str) for i in value):
                    for term in value:
                        btn = with_icon(InteractiveListButton(f"{term}", theme), "search")
                        if annot_manager: btn.clicked.connect(lambda _, t=term: annot_manager.trigger_similar_context(t))
                        cf_layout.addWidget(btn)
                    
                elif isinstance(value, list) and all(isinstance(i, dict) for i in value):
                    for item_dict in value:
                        keys = list(item_dict.keys())
                        if not keys: continue
                        main_val = item_dict[keys[0]]
                        btn = with_icon(InteractiveListButton(f"{main_val}", theme), "pin")
                        if annot_manager: btn.clicked.connect(lambda _, t=main_val: annot_manager.trigger_similar_context(str(t)))
                        cf_layout.addWidget(btn)
                        
                        for sub_key in keys[1:]:
                            sub_lbl = QLabel(f"<i>{item_dict[sub_key]}</i>")
                            sub_lbl.setWordWrap(True)
                            themed_style(sub_lbl, lambda t: f"color: {t.get('text_muted', '#aaa')}; padding-left: 16px; margin-bottom: 4px; border-left: 2px solid {t.get('border', '#444')};", theme)
                            cf_layout.addWidget(sub_lbl)
        else:
            # FALLBACK: Display the raw text beautifully if JSON is totally broken
            err_lbl = with_icon(QLabel("<b>AI Output Formatting Error. Displaying raw data:</b>"), "warning")
            themed_style(err_lbl, lambda t: f"color: {t.get('warning', '#ffaa00')}; margin-bottom: 4px;", theme)
            cf_layout.addWidget(err_lbl)
            
            txt_browser = QTextEdit()
            txt_browser.setPlainText(raw_text_fallback)
            txt_browser.setReadOnly(True)
            themed_style(txt_browser, lambda t: f"background: rgba(0,0,0,0.1); color: {t.get('text_muted', '#aaa')}; border: 1px solid {t.get('border', '#444')}; border-radius: 4px; padding: 4px;", theme)
            
            # Auto-resize height based on content length
            lines = raw_text_fallback.count('\n') + (len(raw_text_fallback) // 80)
            txt_browser.setMinimumHeight(min(400, max(60, lines * 20)))
            cf_layout.addWidget(txt_browser)

    def _toggle(self):
        is_collapsed = self.btn_toggle.isChecked()
        self.content_frame.setVisible(not is_collapsed)
        with_icon(self.btn_toggle, "collapsed" if is_collapsed else "expanded")

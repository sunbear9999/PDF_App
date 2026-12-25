"""Papyrus icons: names in code, Lucide drawings on screen, no emoji (see ``registry.py``)."""
from gui.icons.engine import draw, icon, pixmap, set_theme, theme_color
from gui.icons.registry import FILES, SYMBOLS, resolve, split_symbol
from gui.icons.widgets import add_item, add_tab, icon_html, icon_name, set_help_markdown, with_icon, with_label, with_spec

__all__ = ["FILES", "SYMBOLS", "add_item", "add_tab", "draw", "icon", "icon_html", "pixmap", "resolve", "set_theme",
           "split_symbol", "theme_color", "with_icon", "with_label", "with_spec"]

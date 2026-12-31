"""Styles that follow the theme.

``setStyleSheet(f"color: {theme['accent']}")`` keeps the colours of the moment it ran, so a window that is open
when the user switches theme stays in the old one. Use these instead; ``ThemeManager`` re-runs them on a switch::

    themed_style(label, lambda t: f"color: {t['text_muted']};")
    themed_text(label, lambda t: f"<span style='color:{t['error']}'>Missing</span>")
    hold_theme(self, "_theme", self._fill_rows) # a theme dict kept for later, and what to redo with the new one
    follow_theme(self, self.update_theme)       # anything else

The rule is stored on the widget, not connected to a signal, so nothing outlives the widget.
"""
from __future__ import annotations

import logging
import weakref
from typing import Callable

import shiboken6

log = logging.getLogger(__name__)

_followers: "weakref.WeakSet" = weakref.WeakSet()


def current_theme() -> dict:
    from gui.theme.theme import ThemeManager
    return ThemeManager().get_theme()


def themed_style(widget, build: Callable[[dict], str], theme: dict | None = None) -> None:
    """Set the style sheet ``build(theme)`` now and after every theme change.

    A later plain ``setStyleSheet`` on the same widget wins: the rule then stops applying.
    """
    _bind(widget, "style", build, theme)


def themed_text(widget, build: Callable[[dict], str], theme: dict | None = None) -> None:
    """The same for rich text that names a colour. A later plain ``setText`` wins."""
    _bind(widget, "text", build, theme)


def follow_theme(widget, apply: Callable[[dict], None]) -> None:
    """Call ``apply(theme)`` after every theme change while *widget* exists. Does not call it now."""
    _rules(widget).setdefault("call", []).append(apply)


def follow_own_method(widget) -> None:
    """For an open window that can restyle itself (plugin dialogs too) but follows no theme change yet."""
    method = getattr(widget, "update_theme", None) or getattr(widget, "apply_theme", None)
    if callable(method) and "call" not in _rules(widget):
        follow_theme(widget, method)


def hold_theme(widget, name: str, *then: Callable[[], None]) -> None:
    """Keep the theme dict in attribute *name* current, then call each of *then*."""
    def update(theme: dict) -> None:
        setattr(widget, name, {**(getattr(widget, name) or {}), **theme})
        for step in then:
            step()
    follow_theme(widget, update)


def refresh_followers(theme: dict) -> None:
    """Re-run every rule. ``ThemeManager.set_theme`` calls this; nothing else should."""
    followers = [w for w in list(_followers) if shiboken6.isValid(w)]
    for widget in followers:                            # calls first: they may rebuild rows
        for apply in tuple(widget._theme_rules.get("call", ())):
            if shiboken6.isValid(widget):
                run_safely(widget, apply, theme)
    for widget in followers:
        for kind in ("style", "text"):
            if kind in widget._theme_rules and shiboken6.isValid(widget):
                run_safely(widget, _rerun, widget, kind, theme)


def run_safely(widget, run: Callable, *args) -> None:
    """Restyle one part of the window. An error is logged and the parts after it still get the new theme."""
    try:
        run(*args)
    except Exception:
        log.exception("Could not apply the theme to %s", type(widget).__name__)


def _rules(widget) -> dict:
    rules = widget.__dict__.get("_theme_rules")
    if rules is None:
        rules = widget._theme_rules = {}
        _followers.add(widget)
    return rules


def _bind(widget, kind: str, build, theme: dict | None) -> None:
    _read, write = _ACCESS[kind]
    value = build(theme or current_theme())
    write(widget, value)
    _rules(widget)[kind] = (build, value)


def _rerun(widget, kind: str, theme: dict) -> None:
    build, applied = widget._theme_rules[kind]
    read, write = _ACCESS[kind]
    if read(widget) != applied:
        del widget._theme_rules[kind]                   # something else has styled it since
        return
    value = build(theme)
    if value != applied:
        write(widget, value)
        widget._theme_rules[kind] = (build, value)


_ACCESS = {
    "style": (lambda w: w.styleSheet(), lambda w, css: w.setStyleSheet(css)),
    "text": (lambda w: w.text(), lambda w, text: w.setText(text)),
}

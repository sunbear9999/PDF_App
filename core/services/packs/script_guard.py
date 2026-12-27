"""Keeps program code out of imported blueprints and steps.

A blueprint step may hold a Python script, and a branch a Python condition. Both run with the user's
own rights, so a pack from someone else must not bring them. Plugins are the one kind of pack content
that is code; they have their own warning. Blueprints made on this computer are not affected.
"""
from __future__ import annotations

import ast
from typing import Any

SCRIPT_TYPES = ("PYTHON_SCRIPT", "WORKFLOW.PYTHON_SCRIPT")
TYPE_KEYS = ("step_type", "type_id", "type")
# A comparison of values in ``state``: what the built-in branches use. Nothing here can call out.
PLAIN = (ast.Expression, ast.BoolOp, ast.And, ast.Or, ast.UnaryOp, ast.Not, ast.USub, ast.Compare, ast.Eq,
         ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.In, ast.NotIn, ast.Is, ast.IsNot, ast.Constant,
         ast.List, ast.Tuple, ast.Subscript, ast.Load)


def carries_code(data: Any) -> bool:
    """True when this blueprint or step, or anything nested in it, would run code."""
    if isinstance(data, dict):
        if any(str(data.get(key) or "").strip().upper() in SCRIPT_TYPES for key in TYPE_KEYS) or data.get("script"):
            return True
        if "logic" in data and not _plain_condition(data["logic"]):
            return True
        return any(carries_code(value) for value in data.values())
    return isinstance(data, (list, tuple)) and any(carries_code(value) for value in data)


def _plain_condition(logic: Any) -> bool:
    text = str(logic or "").strip()
    if not text:
        return True
    if "{" in text or "}" in text:              # filled in with other text before it is evaluated
        return False
    try:
        return _plain(ast.parse(text, mode="eval"))
    except (SyntaxError, ValueError, RecursionError):
        return False


def _plain(node: ast.AST) -> bool:
    if isinstance(node, ast.Name):
        return node.id in ("state", "True", "False", "None")
    if isinstance(node, ast.Call):              # state.get(...) only
        called = node.func
        return (isinstance(called, ast.Attribute) and called.attr == "get" and isinstance(called.value, ast.Name)
                and called.value.id == "state" and not node.keywords and all(_plain(arg) for arg in node.args))
    return isinstance(node, PLAIN) and all(_plain(child) for child in ast.iter_child_nodes(node))

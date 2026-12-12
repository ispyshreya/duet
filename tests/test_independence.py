"""The engine must not depend on any UI framework. A UI is a separate program that uses the engine through its
public API (Orchestrator, load_config, load_state) and the session files only."""
import ast
from pathlib import Path

PACKAGE = Path(__file__).resolve().parent.parent / "duet"
UI_FRAMEWORKS = {"streamlit", "tkinter", "customtkinter", "PyQt5", "PyQt6", "PySide2", "PySide6", "wx", "kivy",
                 "gradio", "nicegui", "flet", "dash", "flask", "fastapi", "starlette", "django", "textual", "rich",
                 "urwid", "pywebview", "webview", "eel", "toga", "pygame", "reflex", "panel", "shiny", "tornado",
                 "aiohttp", "uvicorn", "electron", "jinja2"}


def imported_roots(source: str) -> set[str]:
    """Every top-level module imported anywhere in the source, including inside functions and try blocks."""
    roots = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            roots |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            roots.add(node.module.split(".")[0])
    # dynamic imports are no way round the rule
    for node in ast.walk(ast.parse(source)):
        if (isinstance(node, ast.Call) and getattr(node.func, "attr", getattr(node.func, "id", "")) in
                ("import_module", "__import__") and node.args and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)):
            roots.add(node.args[0].value.split(".")[0])
    return roots


def violations(root: Path) -> dict[str, set[str]]:
    found = {}
    for path in sorted(root.rglob("*.py")):
        if bad := imported_roots(path.read_text(encoding="utf-8")) & UI_FRAMEWORKS:
            found[str(path.relative_to(root))] = bad
    return found


def test_the_engine_package_imports_no_ui_framework():
    assert violations(PACKAGE) == {}


def test_the_check_notices_a_ui_import_however_it_is_written(tmp_path):
    (tmp_path / "a.py").write_text("import streamlit as st\n", encoding="utf-8")
    (tmp_path / "b.py").write_text("def f():\n    from tkinter import Tk\n", encoding="utf-8")
    (tmp_path / "c.py").write_text("import importlib\nimportlib.import_module('flask.app')\n", encoding="utf-8")
    (tmp_path / "d.py").write_text("try:\n    import PyQt6.QtWidgets\nexcept ImportError:\n    pass\n",
                                   encoding="utf-8")
    (tmp_path / "ok.py").write_text("import json\nfrom pathlib import Path\nfrom . import sibling\n", encoding="utf-8")
    assert violations(tmp_path) == {"a.py": {"streamlit"}, "b.py": {"tkinter"}, "c.py": {"flask"},
                                    "d.py": {"PyQt6"}}


def test_the_packages_third_party_dependencies_are_only_the_documented_ones():
    allowed = {"pydantic", "psutil"}
    stdlib = __import__("sys").stdlib_module_names
    third_party = set()
    for path in PACKAGE.rglob("*.py"):
        third_party |= {r for r in imported_roots(path.read_text(encoding="utf-8"))
                        if r not in stdlib and r not in {"duet", "__future__"}}
    assert third_party <= allowed, third_party


# --- the web backend is a separate package that depends on the engine, never the reverse -------------------

WEB_PACKAGE = PACKAGE.parent / "duet_web"
WEB_ALLOWED = {"fastapi", "starlette", "uvicorn", "pydantic", "psutil"}


def test_only_the_web_package_imports_a_web_framework():
    assert violations(PACKAGE) == {}
    assert any("fastapi" in roots for roots in (imported_roots(p.read_text(encoding="utf-8"))
                                                for p in WEB_PACKAGE.rglob("*.py")))  # the check can see it


def test_the_engine_never_imports_the_web_package():
    for path in PACKAGE.rglob("*.py"):
        assert "duet_web" not in imported_roots(path.read_text(encoding="utf-8")), path


def test_the_web_packages_third_party_dependencies_are_only_the_documented_ones():
    stdlib = __import__("sys").stdlib_module_names
    third_party = set()
    for path in WEB_PACKAGE.rglob("*.py"):
        third_party |= {r for r in imported_roots(path.read_text(encoding="utf-8"))
                        if r not in stdlib and r not in {"duet", "duet_web", "__future__"}}
    assert third_party <= WEB_ALLOWED, third_party

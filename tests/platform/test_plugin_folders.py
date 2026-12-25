"""Imported plugins are kept outside the program folder and still load."""
import sys
import zipfile

import pytest

from core.plugins import plugin_folders as folders, plugin_loader
from core.utils import app_paths

PLUGIN = '''
from .helper import VALUE
class Plugin:
    plugin_id, name, version, dependencies = "{id}", "Demo", "{version}", []
    value = VALUE
    def __getattr__(self, name): raise AttributeError(name)
    on_load = on_register = register_blueprints = register_workspace_tools = lambda self, *a: None
    register_ontology_types = get_dock_spec = register_gui_extensions = lambda self, *a: None
    on_project_open = on_project_close = on_unload = lambda self, *a: None
'''


def _plugin(root, name, version, value=1):
    folder = root / name
    folder.mkdir(parents=True)
    text = PLUGIN.format(id=name, version=version).replace(
        'plugin_id, name, version, dependencies = "%s", "Demo", "%s", []' % (name, version),
        'plugin_id = "%s"\n    name = "Demo"\n    version = "%s"\n    dependencies = []' % (name, version))
    (folder / "plugin.py").write_text(text, encoding="utf-8")
    (folder / "helper.py").write_text(f"VALUE = {value}\n", encoding="utf-8")
    return folder


@pytest.fixture
def roots(tmp_path, monkeypatch):
    bundled, user = tmp_path / "program", tmp_path / "user"
    bundled.mkdir(), user.mkdir()
    monkeypatch.setattr(app_paths, "bundled_plugins_dir", lambda: str(bundled))
    monkeypatch.setattr(app_paths, "user_plugins_dir", lambda base="": str(user))
    yield bundled, user
    for name in [n for n in sys.modules if n.startswith("plugins.demo_")]:
        del sys.modules[name]


def test_a_user_plugin_loads_with_relative_imports(roots):
    _plugin(roots[1], "demo_user", "1.0", value=42)
    found = plugin_loader._discover_plugins()
    assert found["demo_user"].value == 42
    assert plugin_loader.scan_plugin_dirs()[0]["plugin_id"] == "demo_user"


def test_only_a_newer_user_copy_replaces_a_bundled_plugin(roots):
    bundled, user = roots
    _plugin(bundled, "demo_same", "1.10.0")
    old = _plugin(user, "demo_same", "1.9.0")
    assert folders.plugin_folders()["demo_same"] == str(bundled / "demo_same")
    (old / "plugin.py").write_text((old / "plugin.py").read_text().replace("1.9.0", "1.11.0"))
    assert folders.plugin_folders()["demo_same"] == str(old)


def test_version_is_read_from_every_bundled_plugin():
    found = folders.folders_in(app_paths.resource("plugins"))
    assert found and all(folders._version(path) for path in found.values())


def test_a_plugin_pack_survives_a_restart_and_leaves_downloads_out(roots, tmp_path):
    from core.services.packs.pack_service import PackService
    source = _plugin(roots[0], "demo_pack", "1.0")
    (source / "dbs").mkdir()
    (source / "dbs" / "big.parquet").write_bytes(b"data")
    pack = tmp_path / "x.ppack"
    PackService().export_pack(str(pack), {"plugins": ["demo_pack"]}, name="x")
    names = zipfile.ZipFile(pack).namelist()
    assert "plugins/demo_pack/plugin.py" in names and not any("dbs" in name for name in names)
    assert PackService().import_pack(str(pack), {"plugins": ["demo_pack"]}) == {"plugins": 1}
    assert (roots[1] / "demo_pack" / "plugin.py").is_file()


def test_plugin_settings_are_packed_from_where_the_app_saves_them(monkeypatch, tmp_path):
    from core.plugins.plugin_config import PluginConfig
    from core.services.packs import pack_service
    PluginConfig("demo", app_paths.user_data_dir()).set("colour", "blå")
    assert [item.item_id for item in pack_service.PackService()._collect_plugin_configs()] == ["demo"]


def test_builtin_templates_are_recognised():
    from core.services.packs.pack_service import _load_system_template_ids
    assert _load_system_template_ids()

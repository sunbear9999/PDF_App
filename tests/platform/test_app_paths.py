"""Nothing the user makes may live in the program folder; earlier data is copied, not moved."""
import os
import sys

import pytest

from core.utils import app_paths


@pytest.fixture
def windows(monkeypatch, tmp_path):
    monkeypatch.delenv(app_paths.DATA_DIR_ENV, raising=False)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "AppData" / "Local"))
    monkeypatch.setattr(os.path, "expanduser", lambda value: value.replace("~", str(tmp_path)))
    return tmp_path


def test_windows_uses_one_folder_under_local_appdata(windows):
    expected = str(windows / "AppData" / "Local" / "Papyrus Research")
    assert app_paths.user_data_dir() == expected == app_paths.shared_app_dir()


def test_windows_keeps_using_a_folder_from_an_earlier_build(windows):
    (windows / ".papyrus_data").mkdir()
    assert app_paths.user_data_dir() == str(windows / ".papyrus_data")


def test_linux_folders_are_unchanged(monkeypatch, tmp_path):
    monkeypatch.delenv(app_paths.DATA_DIR_ENV, raising=False)
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    monkeypatch.setattr(os.path, "expanduser", lambda value: value.replace("~", str(tmp_path)))
    assert app_paths.user_data_dir() == str(tmp_path / ".papyrus_data")
    assert app_paths.shared_app_dir() == str(tmp_path / "share" / "Papyrus Research")


def test_packaged_resources_come_from_the_bundle(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert app_paths.resource("icon.png") == str(tmp_path / "icon.png")
    assert app_paths.bundled_plugins_dir() == str(tmp_path / "plugins")


def test_copy_once_keeps_the_original_and_never_overwrites(tmp_path):
    old, new = tmp_path / "old", tmp_path / "data" / "new"
    old.mkdir()
    (old / "laws.db").write_text("first")
    assert app_paths.copy_once(str(old), str(new)) is True
    (new / "laws.db").write_text("changed by the user")
    assert app_paths.copy_once(str(old), str(new)) is False
    assert (new / "laws.db").read_text() == "changed by the user"
    assert (old / "laws.db").read_text() == "first"


def test_an_interrupted_copy_is_retried(tmp_path):
    old, new = tmp_path / "old", tmp_path / "new"
    old.mkdir()
    (old / "a").write_text("complete")
    (tmp_path / "new.incoming").mkdir()
    (tmp_path / "new.incoming" / "a").write_text("comp")
    assert app_paths.copy_once(str(old), str(new)) is True
    assert (new / "a").read_text() == "complete"

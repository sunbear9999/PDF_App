from __future__ import annotations

import os
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from core.plugins.papyrus_api import PapyrusAPI
from core.services.project.network_access_service import NetworkAccessService
from gui.components.plugin_network_access import set_plugin_network_permission


APP = QApplication.instance() or QApplication([])


def test_user_confirmed_network_grant_is_immediately_visible_and_persisted(tmp_path):
    service = NetworkAccessService(str(tmp_path))
    core = SimpleNamespace(network_access_service=service)
    core.user_data_dir = str(tmp_path)
    api = PapyrusAPI(
        core,
        plugin_id="historical_archives",
        network_hosts=["loc.gov", "archive.org"],
    )
    parent = QWidget()
    assert api.network.is_allowed is False
    with patch.object(
        QMessageBox,
        "question",
        return_value=QMessageBox.StandardButton.Yes,
    ):
        assert set_plugin_network_permission(
            parent,
            core,
            "historical_archives",
            ["loc.gov", "archive.org"],
            True,
        )
    assert service.is_granted("historical_archives")
    assert api.network.is_allowed is True
    assert api.network.allowed_hosts == ("loc.gov", "archive.org")
    reloaded = NetworkAccessService(str(tmp_path))
    assert reloaded.is_granted("historical_archives")

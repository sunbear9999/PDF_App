"""AI Setup, full list: Every optional small model, with its technical details.

A part of ``AISetupSettingsTab``, which holds the shared state (``_ctx``, ``_bus``, ``_theme``,
``_setup_snapshot``).
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog, QFrame, QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout, QWidget

from core.services.system.install_manager import InstallState
from gui.components.sentence_role_setup_card import SentenceRoleSetupCard, catalog_detail_labels
from gui.components.settings_styles import theme_value as _t
from gui.theme.live_style import themed_style

# Optional models are optional: "missing" reads as a fault, so say it plainly.
_STATE_LABELS = {"missing": "Not installed (optional)", "ready": "Installed"}


class OptionalModelsSection:
    def _build_pipeline_models_section(self, t: dict) -> QWidget:

        w = QWidget()
        themed_style(w, lambda t: f"background: {_t(t, 'bg_main')};", t)
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        lay.addWidget(self._make_section_hdr("All optional small models", t))

        blurb = QLabel(
            "Small models that each improve one task. Papyrus has a built-in "
            "method for every one of them, so it works without them. The usual "
            "choices are at the top of this page; this is the complete list."
        )
        blurb.setWordWrap(True)
        themed_style(blurb, lambda t: f"color: {_t(t, 'text_muted')}; background: transparent; font-size: 12px;", t)
        lay.addWidget(blurb)

        self._role_card = SentenceRoleSetupCard(self._ctx, t)
        lay.addWidget(self._role_card)
        svc = getattr(self._ctx, "model_dependency_service", None)
        self._dep_rows.clear()
        if not svc:
            note = QLabel("Model dependency service unavailable.")
            themed_style(note, lambda t: f"color: {_t(t, 'text_muted')}; background: transparent;", t)
            lay.addWidget(note)
            return w

        try:
            dependencies = svc.list_dependencies(probe=False)
        except Exception as exc:
            err = QLabel(f"Could not load the optional models: {exc}")
            err.setWordWrap(True)
            themed_style(err, lambda t: f"color: {_t(t, 'text_muted')}; background: transparent;", t)
            lay.addWidget(err)
            return w

        for dep in dependencies:
            row = QFrame()
            themed_style(row, lambda t: (
                f"QFrame {{ background: {_t(t,'bg_panel')}; border: 1px solid {_t(t, 'border', '#444')}; "
                f"border-radius: 6px; }}"), t)
            rlay = QVBoxLayout(row)
            rlay.setContentsMargins(12, 10, 12, 10)
            rlay.setSpacing(4)

            top = QHBoxLayout()
            name = QLabel(dep["label"])
            themed_style(name, lambda t: f"color: {_t(t, 'text_main')}; background: transparent; font-weight: 700;", t)
            top.addWidget(name)
            size = QLabel(dep.get("size_hint") or "")
            themed_style(size, lambda t: f"color: {_t(t, 'text_muted')}; background: transparent; font-size: 11px;", t)
            top.addWidget(size)
            top.addStretch()

            status = QLabel("")
            themed_style(status, lambda t: f"color: {_t(t, 'text_muted')}; background: transparent; font-size: 12px;", t)
            top.addWidget(status)

            btn = QPushButton("Install")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            themed_style(btn, lambda t: (
                f"QPushButton {{ background: {_t(t, 'accent', '#4a9eff')}; color: white; border: none; "
                f"border-radius: 4px; padding: 4px 12px; }} "
                f"QPushButton:disabled {{ background: {_t(t, 'border', '#444')}; color: {_t(t, 'text_muted')}; }}"), t)
            btn.clicked.connect(lambda _=False, d=dep["id"]: self._on_install_dependency(d))
            top.addWidget(btn)
            rlay.addLayout(top)

            desc = QLabel(dep["description"])
            desc.setWordWrap(True)
            themed_style(desc, lambda t: f"color: {_t(t, 'text_muted')}; background: transparent; font-size: 11px;", t)
            rlay.addWidget(desc)
            for detail in catalog_detail_labels(dep, t):
                rlay.addWidget(detail)
            if dep.get("repository"):
                manifest = QLabel(
                    f"{dep.get('repository')} @ {dep.get('revision') or 'unpinned'}"
                )
                manifest.setWordWrap(True)
                manifest.setTextInteractionFlags(
                    Qt.TextInteractionFlag.TextSelectableByMouse
                )
                themed_style(manifest, lambda t: f"color: {_t(t, 'text_muted')}; background: transparent; font-size: 11px;", t)
                rlay.addWidget(manifest)
            destination = QLabel(dep.get("destination") or "")
            destination.setWordWrap(True)
            destination.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            themed_style(destination, lambda t: f"color: {_t(t, 'text_muted')}; background: transparent; font-size: 11px;", t)
            rlay.addWidget(destination)

            if dep.get("kind") in {"onnx_hf", "manual"}:
                model_actions = QHBoxLayout()
                import_btn = QPushButton("Import model folder…")
                import_btn.clicked.connect(
                    lambda _=False, d=dep["id"]: self._on_import_dependency(d)
                )
                model_actions.addWidget(import_btn)
                remove_btn = QPushButton("Remove")
                remove_btn.clicked.connect(
                    lambda _=False, d=dep["id"]: self._on_remove_dependency(d)
                )
                model_actions.addWidget(remove_btn)
                model_actions.addStretch()
                rlay.addLayout(model_actions)
            else:
                import_btn = None
                remove_btn = None

            lay.addWidget(row)
            self._dep_rows[dep["id"]] = {
                "status": status, "button": btn, "import_button": import_btn,
                "remove_button": remove_btn,
                "log": [], "destination": dep.get("destination") or "",
            }

        self._refresh_pipeline_models()
        return w

    def _refresh_pipeline_models(self) -> None:
        if not getattr(self._ctx, 'model_readiness_service', None):
            return
        from gui.components.artifact_tasks import ArtifactTaskRunner
        if not hasattr(self, '_readiness_runner'):
            self._readiness_runner = ArtifactTaskRunner(self._ctx, self, service_name='model_readiness_service')
            self._readiness_runner.completed.connect(self._readiness_ready)
            self._readiness_runner.failed.connect(self._readiness_failed)
            self.destroyed.connect(self._readiness_runner.shutdown)
        self._readiness_runner.start('read')

    def _readiness_failed(self, error):
        for refs in self._dep_rows.values():
            refs['status'].setText('Readiness check failed')
            refs['status'].setToolTip(error)

    def _readiness_ready(self, operation):
        result, self._readiness_runner.result = self._readiness_runner.result or {}, None
        if getattr(self, '_role_card', None):
            self._role_card.apply_snapshot(result)
        self._apply_pipeline_models(result.get('dependencies') or [])

    def _apply_pipeline_models(self, dependencies):
        for dep in dependencies:
            refs = self._dep_rows.get(dep["id"])
            if not refs:
                continue
            status: QLabel = refs["status"]
            btn: QPushButton = refs["button"]
            if self._show_dependency_job(dep["id"]):
                continue
            state = str(dep.get("status") or "missing").lower()
            status.setText(_STATE_LABELS.get(state, state.title()))
            status.setToolTip(
                f"State: {state}\nDestination: {dep.get('destination') or ''}\n"
                f"Repository: {dep.get('repository') or ''}\n"
                f"Revision: {dep.get('revision') or ''}\n"
                + "\n".join(refs.get("log") or [])
            )
            remove_btn = refs.get("remove_button")
            if remove_btn:
                remove_btn.setEnabled(state in {"ready", "broken", "incompatible"})
            if state == "ready":
                btn.setText("Ready")
                btn.setEnabled(False)
            elif not dep["installable"]:
                btn.setText("Manual")
                btn.setEnabled(False)
            else:
                btn.setText("Repair" if state in {"broken", "incompatible"} else "Install")
                btn.setEnabled(True)

    def _on_install_dependency(self, dep_id: str) -> None:
        installer = getattr(self._ctx, "model_install_service", None)
        if not installer:
            return
        job = installer.job(dep_id)
        if job is not None and job.active:
            installer.cancel(dep_id)
        else:
            installer.start(dep_id)

    def _on_install_changed(self, key: str) -> None:
        """Rows follow the application's queue, which outlives this tab."""
        installer = getattr(self._ctx, "model_install_service", None)
        dep_id = next((d for d in self._dep_rows if installer and installer.key(d) == key), None)
        if dep_id is None:
            return
        self._show_dependency_job(dep_id)
        job = installer.job(dep_id)
        if job is not None and not job.active:
            self._refresh_pipeline_models()

    def _show_dependency_job(self, dep_id: str) -> bool:
        installer = getattr(self._ctx, "model_install_service", None)
        job = installer.job(dep_id) if installer else None
        refs = self._dep_rows.get(dep_id) or {}
        if job is None or not refs:
            return False
        refs["status"].setText("Not installed: see the message at the top of this page"
                               if job.state is InstallState.FAILED else job.message.split(":")[0][:60])
        refs["status"].setToolTip(job.details)
        if job.active:
            refs["button"].setText("Cancel")
            refs["button"].setEnabled(job.state is not InstallState.CANCELLING)
        return job.active

    def _on_import_dependency(self, dep_id: str):
        if not getattr(self._ctx, "model_install_service", None):
            return
        folder = QFileDialog.getExistingDirectory(self, "Import model folder")
        if not folder:
            return
        self._ctx.model_install_service.start(dep_id, "import", folder)

    def _on_remove_dependency(self, dep_id: str):
        svc = getattr(self._ctx, "model_install_service", None)
        if not svc:
            return
        answer = QMessageBox.question(
            self,
            "Remove optional model",
            "Remove this locally downloaded model? It can be installed or "
            "imported again later.",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        result = svc.remove(dep_id)
        refs = self._dep_rows.get(dep_id) or {}
        if not result.get("ok") and refs.get("status"):
            refs["status"].setText("Remove failed")
            refs["status"].setToolTip(str(result.get("error") or "Remove failed"))
        self._refresh_pipeline_models()

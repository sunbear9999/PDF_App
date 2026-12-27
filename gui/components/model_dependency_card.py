"""Catalog-driven model controls on the application's install queue."""
from PySide6.QtCore import Signal, Qt
from PySide6.QtWidgets import (QGroupBox, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QFileDialog,
                               QCheckBox)
from gui.components.artifact_actions import bind_artifact_action
from gui.components.sentence_role_setup_card import catalog_detail_labels
from core.services.system.install_manager import InstallState

MAX_STATUS_CHARS = 320
MAX_LOG_CHARS = 4000


class ModelDependencyCard(QGroupBox):
    changed = Signal()
    busy_changed = Signal(bool)

    def __init__(self, app_context, parent=None):
        super().__init__(parent)
        self.ctx, self.dependency = app_context, {}
        self._closing = self._busy = False
        layout = QVBoxLayout(self)
        self.description, self.status = QLabel(self), QLabel(self)
        self.description.setWordWrap(True)
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.description)
        layout.addWidget(self.status)
        # Optional resources (GLiNER, gazetteer, language model) are used only when switched on.
        self.use_box = QCheckBox("Use in this project's entity extraction", self)
        self.use_box.setToolTip("Off by default. Switching it on makes the Entities stage re-run with this resource.")
        self.use_box.toggled.connect(self._set_used)
        layout.addWidget(self.use_box)
        self.details = QVBoxLayout()
        layout.addLayout(self.details)
        bar = QHBoxLayout()
        self.install_button = QPushButton("Install / repair", self)
        self.import_button = QPushButton("Import model…", self)
        self.validate_button = QPushButton("Validate", self)
        for button, callback in ((self.install_button, self.install), (self.import_button, self.import_model), (self.validate_button, self.validate_model)):
            button.clicked.connect(callback)
            bar.addWidget(button)
        layout.addLayout(bar)
        for name, label in (("install", "Install or Repair Selected Model"), ("import_model", "Import Model Folder"), ("validate_model", "Validate Model")):
            bind_artifact_action(app_context, self, "intelligence.model." + name, label, getattr(self, name), "toolbar:intelligence:models")
        if self._installer:
            self._installer.installs.changed.connect(self._job_changed)

    def set_dependency(self, dependency):
        self.dependency = dict(dependency)
        self.setTitle(dependency.get("label") or dependency.get("id") or "Model")
        self.description.setText(dependency.get("description") or "")
        self.description.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setText(f"{dependency.get('status') or 'unknown'} · {dependency.get('size_hint') or 'size varies'}")
        if dependency.get("last_error"):
            self.status.setText(self.status.text() + " · Last operation: " + dependency["last_error"][-MAX_STATUS_CHARS:])
            self.status.setToolTip(dependency["last_error"][-MAX_LOG_CHARS:])
        self.install_button.setEnabled(bool(dependency.get("installable")))
        self._show_use_box()
        self.import_button.setVisible(dependency.get("kind") in {"manual", "onnx_hf"})
        while self.details.count():
            if widget := self.details.takeAt(0).widget():
                widget.deleteLater()
        for label in catalog_detail_labels(dependency, "palette(text)"):
            label.setStyleSheet("")
            label.setTextFormat(Qt.TextFormat.PlainText)
            self.details.addWidget(label)
        job = self._job()
        if job is not None and job.active:
            self._show_job()

    def _show_use_box(self):
        """Read/write the project setting off-thread (ModelReadinessService owns its locks)."""
        key = self.dependency.get("setting_key")
        available = bool(key and getattr(self.ctx, "model_readiness_service", None))
        self.use_box.setVisible(available)
        self.use_box.setEnabled(False)
        if available:
            self._setting_runner().start("resource_enabled", setting_key=key)

    def _setting_runner(self):
        if getattr(self, "_settings", None) is None:
            from gui.components.artifact_tasks import ArtifactTaskRunner
            self._settings = ArtifactTaskRunner(self.ctx, self, service_name="model_readiness_service")
            self._settings.completed.connect(self._setting_read)
            self._settings.failed.connect(self.status.setText)
            self.destroyed.connect(self._settings.shutdown)
        return self._settings

    def _setting_read(self, operation):
        enabled, self._settings.result = bool(self._settings.result), None
        self.use_box.blockSignals(True)
        self.use_box.setChecked(enabled)
        self.use_box.setEnabled(self.dependency.get("status") == "ready")
        self.use_box.blockSignals(False)
        if operation == "set_resource_enabled":
            self.changed.emit()

    def _set_used(self, enabled):
        key = self.dependency.get("setting_key")
        if key and getattr(self.ctx, "model_readiness_service", None):
            self.use_box.setEnabled(False)
            self._setting_runner().start("set_resource_enabled", setting_key=key, enabled=bool(enabled))

    def install(self):
        job = self._job()
        if job is not None and job.active:
            self.ctx.model_install_service.cancel(self.dependency["id"])
        else:
            self._start("install")

    def import_model(self):
        folder = QFileDialog.getExistingDirectory(self, "Import model folder")
        if folder:
            self._start("import", folder)

    def validate_model(self):
        self._start("validate")

    @property
    def _installer(self):
        return getattr(self.ctx, "model_install_service", None)

    def _job(self):
        return self._installer.job(self.dependency.get("id", "")) if self._installer else None

    def _start(self, action, folder=""):
        job = self._job()
        if self._closing or not self._installer or (job is not None and job.active):
            return
        self._installer.start(self.dependency["id"], action, folder)

    def _job_changed(self, key):
        """The queue belongs to the application; this card only shows what it says."""
        if self._closing or not self._installer or key != self._installer.key(self.dependency.get("id", "")):
            return
        self._show_job()
        job = self._job()
        if job is not None and not job.active:
            self.changed.emit()

    def _show_job(self):
        job = self._job()
        busy = bool(job and job.active)
        if busy != self._busy:
            self._busy = busy
            self.busy_changed.emit(busy)
        self.install_button.setText("Cancel" if busy else "Install / repair")
        self.install_button.setEnabled(job.state is not InstallState.CANCELLING if busy
                                       else bool(self.dependency.get("installable")))
        self.import_button.setEnabled(not busy)
        self.validate_button.setEnabled(not busy)
        if job is None:
            return
        text = f"{job.message} · {job.percent}%" if busy and job.percent >= 0 else job.message
        self.status.setText((text or "Working…")[:MAX_STATUS_CHARS])
        self.status.setToolTip(job.details[-MAX_LOG_CHARS:])

    def shutdown(self):
        """Closing a window does not stop an installation; it continues in the queue."""
        self._closing = True

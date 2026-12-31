"""AI Setup, full list: Backends, the full list of models and the hardware line.

A part of ``AISetupSettingsTab``, which holds the shared state (``_ctx``, ``_bus``, ``_theme``,
``_setup_snapshot``).
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QButtonGroup, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from gui.components.ai_setup.rows import _BackendCard, _InstalledModelRow, _CatalogModelRow
from gui.components.settings_styles import theme_value as _t, label_style as _label_style, card_style as _card_style
from gui.theme.live_style import themed_style, themed_text


class ModelsSection:
    def _build_hardware_section(self, t: dict) -> QWidget:

        w = QWidget()
        themed_style(w, lambda t: f"background: {_t(t, 'bg_main')};", t)
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addWidget(self._make_section_hdr("Hardware", t))

        card = QFrame()
        card.setFrameShape(QFrame.Shape.StyledPanel)
        themed_style(card, lambda t: f"QFrame {{ {_card_style(t)} }}", t)
        grid = QGridLayout(card)
        grid.setContentsMargins(14, 10, 14, 10)
        grid.setSpacing(8)

        def _lbl(text):
            l = QLabel(text)
            themed_style(l, lambda t: f"color: {_t(t, 'text_muted')}; background: transparent; border: none;", t)
            return l

        def _val():
            l = QLabel("Detecting…")
            themed_style(l, lambda t: f"color: {_t(t, 'text_main')}; background: transparent; border: none;", t)
            return l

        self._hw_ram_lbl = _val()
        self._hw_gpu_lbl = _val()
        self._hw_rec_lbl = _val()
        self._hw_rec_lbl.setWordWrap(True)

        grid.addWidget(_lbl("RAM:"), 0, 0)
        grid.addWidget(self._hw_ram_lbl, 0, 1)
        grid.addWidget(_lbl("GPU:"), 1, 0)
        grid.addWidget(self._hw_gpu_lbl, 1, 1)
        grid.addWidget(_lbl("Recommendation:"), 2, 0, Qt.AlignmentFlag.AlignTop)
        grid.addWidget(self._hw_rec_lbl, 2, 1)
        grid.setColumnStretch(1, 1)

        lay.addWidget(card)
        return w

    def _build_backends_section(self, t: dict) -> QWidget:
        w = QWidget()
        themed_style(w, lambda t: f"background: {_t(t, 'bg_main')};", t)
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        lay.addWidget(self._make_section_hdr("AI Backends", t))
        self._backends_container_lay = QVBoxLayout()
        self._backends_container_lay.setSpacing(8)
        lay.addLayout(self._backends_container_lay)
        return w

    def _build_models_section(self, t: dict) -> QWidget:

        w = QWidget()
        themed_style(w, lambda t: f"background: {_t(t, 'bg_main')};", t)
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        hdr_row = QHBoxLayout()
        self._models_hdr = self._make_section_hdr("Models", t)
        self._models_backend_lbl = QLabel("")
        themed_style(self._models_backend_lbl, lambda t: _label_style(t, muted=True, size=12), t)
        hdr_row.addWidget(self._models_hdr)
        hdr_row.addWidget(self._models_backend_lbl)
        hdr_row.addStretch()
        lay.addLayout(hdr_row)

        # Sub-header: installed
        inst_hdr = QLabel("Installed")
        themed_style(inst_hdr, lambda t: f"color: {_t(t, 'text_muted')}; font-size: 12px; font-weight: 600; background: transparent;", t)
        lay.addWidget(inst_hdr)

        self._installed_models_container = QWidget()
        themed_style(self._installed_models_container, lambda t: f"background: {_t(t, 'bg_main')};", t)
        self._installed_models_lay = QVBoxLayout(self._installed_models_container)
        self._installed_models_lay.setContentsMargins(0, 0, 0, 0)
        self._installed_models_lay.setSpacing(2)
        lay.addWidget(self._installed_models_container)

        self._no_models_lbl = QLabel("No models installed yet.")
        themed_style(self._no_models_lbl, lambda t: _label_style(t, muted=True, size=12), t)
        lay.addWidget(self._no_models_lbl)

        # Filter tabs + available header
        filter_row = QHBoxLayout()
        avail_hdr = QLabel("Available")
        themed_style(avail_hdr, lambda t: f"color: {_t(t, 'text_muted')}; font-size: 12px; font-weight: 600; background: transparent;", t)
        filter_row.addWidget(avail_hdr)
        filter_row.addStretch()

        self._filter_group = QButtonGroup(self)
        self._filter_group.setExclusive(True)
        for label in ("All", "Chat", "Embedding", "Vision"):
            btn = QPushButton(label)
            btn.setCheckable(True)
            btn.setFixedHeight(26)
            themed_style(btn, lambda t: (
                f"QPushButton {{ background: {_t(t, 'bg_panel')}; color: {_t(t, 'text_muted')}; border: 1px solid {_t(t, 'border')}; "
                f"border-radius: 4px; padding: 0 12px; font-size: 11px; }}"
                f"QPushButton:checked {{ background: {_t(t, 'accent')}; color: #fff; border-color: {_t(t, 'accent')}; }}"
                f"QPushButton:hover:!checked {{ color: {_t(t, 'text_main')}; }}"), t)
            filter_row.addWidget(btn)
            self._filter_group.addButton(btn)
        self._filter_group.buttons()[0].setChecked(True)
        self._filter_group.buttonClicked.connect(self._on_filter_changed)
        lay.addLayout(filter_row)

        self._catalog_container = QWidget()
        themed_style(self._catalog_container, lambda t: f"background: {_t(t, 'bg_main')};", t)
        self._catalog_lay = QVBoxLayout(self._catalog_container)
        self._catalog_lay.setContentsMargins(0, 0, 0, 0)
        self._catalog_lay.setSpacing(4)
        lay.addWidget(self._catalog_container)

        # HuggingFace browse link — populated with backend-specific URL in _refresh_models_section
        self._hf_link_lbl = QLabel()
        self._hf_link_lbl.setOpenExternalLinks(True)
        themed_style(self._hf_link_lbl, lambda t: f"color: {_t(t, 'accent')}; background: transparent; font-size: 12px;", t)
        self._hf_link_lbl.setVisible(False)
        lay.addWidget(self._hf_link_lbl)
        return w

    def _refresh_hardware(self) -> None:

        info = getattr(self, '_setup_snapshot', {}).get('hardware') or {}

        ram = info.get("ram_gb", 0)
        gpu = info.get("gpu_name", "Not detected")
        vram = info.get("vram_gb", 0)

        self._hw_ram_lbl.setText(f"{ram} GB" if ram else "Unknown")
        gpu_has_vram = vram and vram > 0
        self._hw_gpu_lbl.setText(f"{gpu}  ({vram} GB VRAM)" if gpu_has_vram else gpu)

        gpu_detected = gpu and gpu not in ("Not detected", "Unknown")
        if vram >= 10:
            rec = "GPU detected — can run large models (13B+ at Q4)."
        elif vram >= 6:
            rec = "GPU detected — recommended: models up to 8B at Q4."
        elif vram >= 4:
            rec = "GPU detected — recommended: 3B–7B models at Q4."
        elif gpu_detected and not gpu_has_vram:
            # GPU visible via lspci but VRAM couldn't be queried (AMD without ROCm)
            if ram >= 8:
                rec = "GPU detected (VRAM unknown). Try small models first (E2B / 3B at Q4)."
            else:
                rec = "GPU detected (VRAM unknown). Recommend Gemma 4 E2B or Llama 3.2 3B."
        elif ram >= 16:
            rec = "No dedicated GPU detected. CPU inference available — recommend 3B–7B models."
        elif ram >= 8:
            rec = "Limited RAM. Recommend small models (3B at Q4) for CPU inference."
        else:
            rec = "Hardware details unavailable. Start with a small model (3B at Q4)."

        self._hw_rec_lbl.setText(rec)

    def _populate_backend_cards(self) -> None:
        registry = getattr(self._ctx, "llm_backend_registry", None)
        if not registry:
            return
        self._clear_layout(self._backends_container_lay)
        self._backend_cards.clear()

        for spec in registry.get_all():
            card = _BackendCard(spec, self._theme, self._bus, self)
            self._backend_cards[spec.id] = card
            self._backends_container_lay.addWidget(card)

    def _refresh_backend_cards(self) -> None:
        svc = getattr(self._ctx, "ai_setup_service", None)
        if svc:
            try:
                self._active_backend_id = svc.get_active_backend_id()
            except Exception:
                pass
        for card in self._backend_cards.values():
            card.refresh(self._active_backend_id, getattr(self, "_setup_snapshot", {}).get("backends", {}).get(card._spec.id))

        self._request_setup_snapshot()

    def _request_setup_snapshot(self):
        if not getattr(self._ctx, 'model_readiness_service', None):
            return
        from gui.components.artifact_tasks import ArtifactTaskRunner
        if not hasattr(self, '_setup_reader'):
            self._setup_reader = ArtifactTaskRunner(self._ctx, self, service_name='model_readiness_service')
            self._setup_reader.completed.connect(self._setup_ready)
            self._setup_reader.failed.connect(self._readiness_failed)
            self.destroyed.connect(self._setup_reader.shutdown)
        self._setup_reader.start('read_setup', backend_id=self._active_backend_id)

    def _setup_ready(self, operation):
        result, self._setup_reader.result = self._setup_reader.result or {}, None
        if result.get('backend_id') != self._active_backend_id:
            return
        self._setup_snapshot = result
        self._models_backend_lbl.setToolTip('\n'.join(result.get('diagnostics') or []))
        self._refresh_hardware()
        for card in self._backend_cards.values():
            card.refresh(self._active_backend_id, result.get('backends', {}).get(card._spec.id))
        self._apply_models_section(result.get('installed_models') or [])
        self._apply_tts_section()

    def _refresh_models_section(self) -> None:
        self._request_setup_snapshot()

    def _apply_models_section(self, installed):
        bid = self._active_backend_id
        registry = getattr(self._ctx, "llm_backend_registry", None)
        if not bid or not registry:
            self._models_section.setVisible(False)
            return
        self._models_section.setVisible(True)

        spec = registry.get(bid)
        if not spec:
            return

        self._models_backend_lbl.setText(f"({spec.name})")
        self._clear_layout(self._installed_models_lay)

        self._no_models_lbl.setVisible(len(installed) == 0)
        for m in installed:
            self._installed_models_lay.addWidget(
                _InstalledModelRow(m, bid, self._theme, self._bus)
            )

        installed_ids = {m.id for m in installed}
        installed_base = {m.id.split(":")[0] for m in installed}

        self._clear_layout(self._catalog_lay)
        self._catalog_rows[bid] = {}
        active_filter = self._get_active_filter()

        for m in spec.catalog:
            if active_filter != "all" and active_filter not in m.tags:
                continue
            row = _CatalogModelRow(m, bid, self._theme, self._bus)
            if m.id in installed_ids or m.id.split(":")[0] in installed_base:
                row.mark_installed()
            self._catalog_lay.addWidget(row)
            self._catalog_rows[bid][m.id] = row

        # HuggingFace browse link
        if bid == "ollama":
            hf_url = "https://ollama.com/library"
            link_text = "Browse more models on ollama.com →"
        else:
            hf_url = "https://huggingface.co/models?library=gguf&sort=trending"
            link_text = "Browse GGUF models on HuggingFace →"
        themed_text(self._hf_link_lbl, lambda t: (
            f"<a href='{hf_url}' style='color:{_t(t, 'accent', '#0078D7')}; text-decoration:none;'>{link_text}</a>"),
            self._theme)
        self._hf_link_lbl.setVisible(True)

        self._refresh_defaults_combos(installed)

    def _on_filter_changed(self, _btn) -> None:
        self._refresh_models_section()

    def _get_active_filter(self) -> str:
        checked = self._filter_group.checkedButton()
        return checked.text().lower() if checked else "all"

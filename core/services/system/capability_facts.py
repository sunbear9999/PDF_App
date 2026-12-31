"""Takes one reading of what is installed, chosen and running. No model is loaded.

It asks files, the model server's list and saved settings, which may take a second or two, so it
always runs off the interface thread. A part that cannot be read counts as "not there".
"""
from __future__ import annotations

import os
from contextlib import nullcontext
from typing import Any, Callable, Dict, FrozenSet, Tuple

from core.models.capability_models import ModelFact, SetupFacts
from core.utils.program_download import find_program

SUGGESTED_CHAT = "gemma4:e2b"
SUGGEST_FROM = "ollama"                         # when no backend is installed yet
ROLES = ("main_answer_model", "embedding_model", "vision_model")


class FactReader:
    def __init__(self, *, backends, llm, setup, roles, dependencies, policy, installs, project_manager,
                 user_data_dir: str = "") -> None:
        self.backends, self.llm, self.setup, self.roles = backends, llm, setup, roles
        self.dependencies, self.policy, self.installs = dependencies, policy, installs
        self.project_manager, self.user_data_dir = project_manager, user_data_dir

    def read(self) -> SetupFacts:
        specs = {spec.id: spec for spec in self.backends.get_all()}
        installed = {key: _safe(spec.is_installed, False) for key, spec in specs.items()}
        active = _safe(self.setup.get_active_backend_id, "")
        if not installed.get(active):
            active = next((key for key, found in installed.items() if found), "")
        models = _safe(specs[active].list_installed_models, []) if active else []
        catalog = _safe(lambda: self.dependencies.list_dependencies(), [])
        settings = _safe(self._settings, {})
        piper, voices = _safe(self._speech, (False, 0))
        return SetupFacts(
            known=True, backends=installed, backend_names={key: spec.name for key, spec in specs.items()},
            backend_id=active, running=bool(active) and _safe(lambda: bool(self.llm.ai_enabled), False),
            switched_off=_safe(self.setup.is_ai_disabled_by_user, False),
            models=tuple(ModelFact(model.id, frozenset(model.tags or ())) for model in models),
            chosen={role: _safe(lambda r=role: self.roles.resolve_role(r), "") for role in ROLES},
            embedding_model=self._embedding_model(active), suggested=suggested_models(specs.get(active or SUGGEST_FROM)),
            dependencies={row["id"]: row["status"] for row in catalog},
            dependency_labels={row["id"]: row["label"] for row in catalog},
            dependency_settings={row["id"]: row["setting_key"] for row in catalog if row.get("setting_key")},
            enabled_settings=frozenset(key for key, value in settings.items() if value is True),
            piper=piper, voices=voices, programs=self._programs(), installing=self.installing())

    def installing(self) -> FrozenSet[str]:
        return frozenset(job.key for job in _safe(self.installs.jobs, []) if job.active)

    def _settings(self) -> Dict[str, Any]:
        with getattr(self.project_manager, "db_lock", None) or nullcontext():
            return dict(self.policy.get_project_settings() or {})

    def _embedding_model(self, backend_id: str) -> str:
        """Ollama always embeds with one fixed model; llama.cpp takes the installed one."""
        return getattr(self.llm.provider, "EMBEDDING_MODEL", "") if backend_id == "ollama" else ""

    def _speech(self) -> Tuple[bool, int]:
        from core.backends.tts_backend import is_piper_installed, list_installed_voices
        return bool(is_piper_installed(self.user_data_dir)), len(list_installed_voices(self.user_data_dir))

    def _programs(self) -> FrozenSet[str]:
        found = {name for name, folders in (("ffmpeg", (r"ffmpeg\bin", r"FFmpeg\bin")),
                                            ("soffice", (r"LibreOffice\program",)))
                 if _safe(lambda n=name, f=folders: find_program(n, f), "")}
        if "soffice" not in found and _safe(lambda: find_program("libreoffice"), ""):
            found.add("soffice")
        if _safe(whisper_in_shared_cache, False):
            found.add("whisper_cache")
        return frozenset(found)


def whisper_in_shared_cache(size: str = "small") -> bool:
    """A Whisper model that another program already put in the usual shared folder."""
    from huggingface_hub import try_to_load_from_cache
    path = try_to_load_from_cache(f"Systran/faster-whisper-{size}", "model.bin")
    return isinstance(path, str) and os.path.isfile(path)


def suggested_models(spec) -> Dict[str, Tuple[str, str]]:
    """The model to name for each purpose: Gemma 4 E2B for chat, else the backend's recommendation."""
    catalog = list(getattr(spec, "catalog", None) or [])
    found = {}
    for tag in ("chat", "embedding", "vision"):
        fitting = [item for item in catalog if tag in (item.tags or ())]
        best = next((item for item in fitting if item.id == SUGGESTED_CHAT), None) \
            or next((item for item in fitting if item.recommended), fitting[0] if fitting else None)
        if best is not None:
            found[tag] = (best.id, f"{best.name} ({_size(best.size_gb)})")
    return found


def _size(size_gb: float) -> str:
    return f"{size_gb:.1f} GB" if size_gb >= 1 else f"{round(size_gb * 1000, -1):.0f} MB"


def _safe(read: Callable[[], Any], default: Any) -> Any:
    try:
        return read()
    except Exception as exc:
        print(f"[Capabilities] Could not check {getattr(read, '__name__', 'a setting')}: {exc}")
        return default

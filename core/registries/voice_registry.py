# core/registries/voice_registry.py
import os

from core.backends.tts_backend import voice_search_dirs


class VoiceRegistry:
    """Installed speech voices, as {display name: full path}."""

    def __init__(self):
        self.voices = {}
        self._scan_local_voices()

    def _scan_local_voices(self):
        self.voices = {}
        for directory in voice_search_dirs():
            for f in sorted(os.listdir(directory)):
                if not f.endswith(".onnx"):
                    continue
                display_name = (f.replace(".onnx", "").replace("voice", "Voice ")
                                .replace("_", " ").replace("-", " ").title())
                self.voices.setdefault(display_name, os.path.join(directory, f))

    def reload(self) -> None:
        """Re-scan voice directories (called after install/remove)."""
        self._scan_local_voices()

    def get_available_voices(self):
        """Returns a dict of {Display Name: path}"""
        return self.voices

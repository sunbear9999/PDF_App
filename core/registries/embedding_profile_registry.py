"""Task prefixes an embedding model expects on documents and queries.

Some embedding models are trained with instruction prefixes (nomic-embed-text:
``search_document: `` for indexed text, ``search_query: `` for what is searched).
Without them every similarity is lower and thresholds become unreliable. A
profile may also lowercase text for an uncased model: through Ollama,
nomic-embed-text maps capitalised words to the unknown token, so "Crow Tribe"
and "Supreme Court" got identical vectors (measured 2026-12-20; lowercased,
0.52 apart). A profile is chosen by model name; a model without one is unchanged.

The profile's digest is part of every vector's identity
(``embedding_identity.embedding_input_hash``), so changing a profile re-embeds
the affected vectors instead of mixing prefixed and unprefixed ones.
Plugins add profiles with ``api.intelligence.register_embedding_profile``.
"""
from __future__ import annotations

import hashlib
import re
import threading
from dataclasses import dataclass
from typing import Dict, List, Optional


@dataclass(frozen=True)
class EmbeddingProfile:
    id: str
    model_pattern: str            # case-insensitive regex searched in the model name
    document_prefix: str = ""
    query_prefix: str = ""
    description: str = ""
    plugin_id: str = ""
    max_tokens: int = 0           # longest text the model reads; 0 = unknown (a running server's own answer wins)
    lowercase: bool = False       # uncased vocabulary: case carries no meaning, capitals become [UNK]

    def matches(self, model_name: str) -> bool:
        return bool(model_name) and re.search(self.model_pattern, model_name, re.IGNORECASE) is not None

    def digest(self) -> str:
        """Empty for a profile that changes nothing, so unprefixed vectors keep their identity."""
        if not self.document_prefix and not self.query_prefix and not self.lowercase:
            return ""
        text = f"{self.id}\x1f{self.document_prefix}\x1f{self.query_prefix}\x1f{int(self.lowercase)}"
        return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]

    def document(self, text: str) -> str:
        return f"{self.document_prefix}{self._case(text)}"

    def query(self, text: str) -> str:
        return f"{self.query_prefix}{self._case(text)}"

    def _case(self, text: str) -> str:
        return text.lower() if self.lowercase else text


PLAIN = EmbeddingProfile(id="plain", model_pattern=r"$^", description="No task prefixes.")

BUILTIN_PROFILES = (
    EmbeddingProfile(
        id="nomic_embed_text", model_pattern=r"nomic-embed-text",
        document_prefix="search_document: ", query_prefix="search_query: ", lowercase=True, max_tokens=2048,
        description="nomic-embed-text: search_document/search_query task prefixes; uncased vocabulary.",
    ),
)


class EmbeddingProfileRegistry:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._profiles: Dict[str, EmbeddingProfile] = {}

    def register(self, profile: EmbeddingProfile) -> None:
        if not profile.id or not profile.model_pattern:
            raise ValueError("An embedding profile needs an id and a model pattern.")
        re.compile(profile.model_pattern)
        with self._lock:
            self._profiles[profile.id] = profile

    def unregister(self, profile_id: str) -> None:
        with self._lock:
            self._profiles.pop(profile_id, None)

    def remove_by_plugin(self, plugin_id: str) -> None:
        with self._lock:
            for key in [k for k, p in self._profiles.items() if plugin_id and p.plugin_id == plugin_id]:
                del self._profiles[key]

    def all(self) -> List[EmbeddingProfile]:
        with self._lock:
            return list(self._profiles.values())

    def resolve(self, model_name: Optional[str]) -> EmbeddingProfile:
        """The last registered matching profile wins, so a plugin can override a built-in one."""
        name = str(model_name or "")
        for profile in reversed(self.all()):
            if profile.matches(name):
                return profile
        return PLAIN


_DEFAULT: Optional[EmbeddingProfileRegistry] = None
_DEFAULT_LOCK = threading.Lock()


def default_registry() -> EmbeddingProfileRegistry:
    """Process-wide registry: the embedding model itself is process-wide."""
    global _DEFAULT
    with _DEFAULT_LOCK:
        if _DEFAULT is None:
            _DEFAULT = EmbeddingProfileRegistry()
            for profile in BUILTIN_PROFILES:
                _DEFAULT.register(profile)
        return _DEFAULT


def profile_for(model_name: Optional[str]) -> EmbeddingProfile:
    return default_registry().resolve(model_name)

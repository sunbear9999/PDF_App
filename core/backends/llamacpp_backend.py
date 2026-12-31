"""
core/backends/llamacpp_backend.py

llama.cpp backend specification.

Runs llama-server in OpenAI-compatible server mode on 127.0.0.1:8080, or a free port when 8080 is taken.
The LlamaCppProvider implements LLMProvider by talking to that HTTP server.
"""
from __future__ import annotations

import json
import math
import os
import platform
import shutil
import threading
import time
from typing import Callable, List, Optional

import requests

from core.llm_manager import (
    CompletionLogprobResult,
    TokenLogprob,
    _LOGPROB_CONNECT_TIMEOUT,
    _LOGPROB_READ_TIMEOUT,
    fetch_openai_completion_logprobs,
    fetch_openai_next_token_logprobs,
    normalize_top_logprobs,
)
from core.backends.llamacpp_embeddings import CONTEXT_TOKENS as EMBEDDING_CONTEXT_TOKENS, EmbeddingServer
from core.registries.llm_backend_registry import BackendSpec, ModelInfo
from core.utils import app_paths, subprocess_utils as subprocess
from core.utils.local_services import LOOPBACK, free_port
from core.utils.program_download import download_file, extract_program

# ---------------------------------------------------------------------------
# Catalog
# ---------------------------------------------------------------------------

LLAMACPP_CATALOG: List[ModelInfo] = [
    ModelInfo(
        id="bartowski/Llama-3.2-3B-Instruct-GGUF/Llama-3.2-3B-Instruct-Q4_K_M.gguf",
        name="Llama 3.2 3B (Q4)",
        size_gb=2.0,
        description="Fast, lightweight. Great for lower-end hardware.",
        tags=["chat"],
        recommended=True,
        quantization="Q4_K_M",
        requires_vram_gb=2.5,
    ),
    ModelInfo(
        id="bartowski/Mistral-7B-Instruct-v0.3-GGUF/Mistral-7B-Instruct-v0.3-Q4_K_M.gguf",
        name="Mistral 7B Instruct v0.3 (Q4)",
        size_gb=4.4,
        description="High quality open model, excellent for analysis.",
        tags=["chat"],
        quantization="Q4_K_M",
        requires_vram_gb=5.0,
    ),
    ModelInfo(
        id="bartowski/Qwen2.5-7B-Instruct-GGUF/Qwen2.5-7B-Instruct-Q4_K_M.gguf",
        name="Qwen 2.5 7B Instruct (Q4)",
        size_gb=4.7,
        description="Strong multilingual reasoning and instruction following.",
        tags=["chat"],
        quantization="Q4_K_M",
        requires_vram_gb=5.5,
    ),
    ModelInfo(
        id="bartowski/gemma-2-9b-it-GGUF/gemma-2-9b-it-Q4_K_M.gguf",
        name="Gemma 2 9B IT (Q4)",
        size_gb=5.8,
        description="Google's efficient model with strong benchmarks.",
        tags=["chat"],
        quantization="Q4_K_M",
        requires_vram_gb=7.0,
    ),
    ModelInfo(
        id="nomic-ai/nomic-embed-text-v1.5-GGUF/nomic-embed-text-v1.5.Q4_K_M.gguf",
        name="Nomic Embed Text v1.5 (Q4)",
        size_gb=0.08,
        description="Required for document search and RAG.",
        tags=["embedding"],
        recommended=True,
        requires_vram_gb=0.1,
    ),
]

_LLAMA_PORT = 8080

# ---------------------------------------------------------------------------
# Binary management helpers
# ---------------------------------------------------------------------------

def _binary_dir(user_data_dir: str = "") -> str:
    base = user_data_dir or app_paths.user_data_dir()
    return os.path.join(base, "bin")


def _install_dir(user_data_dir: str = "") -> str:
    """Directory where the full llama.cpp archive is extracted (includes .so files)."""
    return os.path.join(_binary_dir(user_data_dir), "llamacpp")


def _server_binary(user_data_dir: str = "") -> Optional[str]:
    """Return the absolute path of llama-server, or None if not installed."""
    suffix = ".exe" if platform.system() == "Windows" else ""
    # Primary: inside the extracted archive directory
    primary = os.path.join(_install_dir(user_data_dir), "llama-server" + suffix)
    if os.path.exists(primary):
        return primary
    # Legacy single-file install (older version of this code)
    legacy = os.path.join(_binary_dir(user_data_dir), "llama-server" + suffix)
    if os.path.exists(legacy):
        return legacy
    return shutil.which("llama-server")


def _is_installed(user_data_dir: str = "") -> bool:
    return _server_binary(user_data_dir) is not None


def _get_version(user_data_dir: str = "") -> Optional[str]:
    cmd = _server_binary(user_data_dir)
    if not cmd:
        return None
    try:
        out = subprocess.check_output([cmd, "--version"], timeout=5, stderr=subprocess.STDOUT)
        return out.decode().strip().splitlines()[0]
    except Exception:
        return None


LLAMA_BUILD = "b13703"
LLAMA_RELEASE = f"https://github.com/ggml-org/llama.cpp/releases/download/{LLAMA_BUILD}/"
# The project's "latest" release no longer holds programs, so a tested build is pinned.
# (system, ARM processor) -> (file, SHA-256)
LLAMA_BUILDS = {
    ("Linux", False): ("ubuntu-x64.tar.gz", "fd331c785b2887ca67e22b43183e3d16ba1893113012b7af9b452358a198dfdc"),
    ("Linux", True): ("ubuntu-arm64.tar.gz", "a4a969adc5ed9a3603ef0bcce7f2aa20dc1a8b89e7995e04353d88cf16375c65"),
    ("Darwin", True): ("macos-arm64.tar.gz", "14b46cc5ee16b9c776e08ceb8aec194de3bd01716988c165e3c536d0276c181c"),
    ("Windows", False): ("win-cpu-x64.zip", "f01b8624b1c1cf3d0d6a582195a87eb494559f4c0d3b819d6209e3648232ebdd"),
    ("Windows", True): ("win-cpu-arm64.zip", "151e52b98ed2907d114eba65338b2d6dd91decceafd488b0a58115a0ba3da875"),
}


def _release() -> tuple:
    """(address, SHA-256) of the plain processor build for this computer."""
    machine = platform.machine().lower()
    build = LLAMA_BUILDS.get((platform.system(), "arm" in machine or "aarch" in machine))
    if build is None:
        raise RuntimeError(f"There is no llama.cpp build for this computer ({platform.system()} {machine}).")
    return f"{LLAMA_RELEASE}llama-{LLAMA_BUILD}-bin-{build[0]}", build[1]


def _install(progress_cb: Callable[[str, int], None], user_data_dir: str = "") -> None:
    """Install the pinned llama.cpp build with the libraries that must stay beside it."""
    dest_dir = _install_dir(user_data_dir)
    url, sha256 = _release()
    archive_path = os.path.join(os.path.dirname(dest_dir), url.rsplit("/", 1)[-1])
    progress_cb("Downloading llama.cpp...", 5)
    download_file(url, archive_path, lambda msg, pct: progress_cb(msg, 5 + int(pct * 0.80)), sha256=sha256)
    try:
        progress_cb("Extracting...", 86)
        extract_program(archive_path, dest_dir, "llama-server" + (".exe" if platform.system() == "Windows" else ""))
    finally:
        os.remove(archive_path)

    server = os.path.join(dest_dir, "llama-server")
    if platform.system() != "Windows" and os.path.exists(server):
        os.chmod(server, 0o755)
    if not _is_installed(user_data_dir):
        raise RuntimeError("The llama.cpp download does not contain llama-server.")
    progress_cb("llama.cpp installed successfully.", 100)


def _uninstall(progress_cb: Callable[[str, int], None], user_data_dir: str = "") -> None:
    import shutil as _shutil
    dest = _install_dir(user_data_dir)
    if os.path.isdir(dest):
        _shutil.rmtree(dest)
    # Also remove legacy single-file install
    legacy = os.path.join(_binary_dir(user_data_dir), "llama-server")
    if platform.system() == "Windows":
        legacy += ".exe"
    if os.path.exists(legacy):
        os.remove(legacy)
    progress_cb("llama.cpp removed.", 100)


# ---------------------------------------------------------------------------
# Model directory
# ---------------------------------------------------------------------------

def _model_dir(user_data_dir: str = "") -> str:
    base = user_data_dir or app_paths.user_data_dir()
    return os.path.join(base, "models", "gguf")


def _list_installed_models(user_data_dir: str = "") -> List[ModelInfo]:
    md = _model_dir(user_data_dir)
    if not os.path.isdir(md):
        return []
    results = []
    for fname in os.listdir(md):
        if not fname.endswith(".gguf"):
            continue
        fpath = os.path.join(md, fname)
        size_gb = round(os.path.getsize(fpath) / (1024 ** 3), 2)
        catalog_entry = next((c for c in LLAMACPP_CATALOG if os.path.basename(c.id) == fname), None)
        tags = catalog_entry.tags if catalog_entry else ["embedding" if is_embedding_file(fname) else "chat"]
        results.append(ModelInfo(
            id=fname,
            name=catalog_entry.name if catalog_entry else fname,
            size_gb=size_gb,
            description=catalog_entry.description if catalog_entry else "",
            tags=tags,
        ))
    return results


def _pull_model(model_id: str, progress_cb: Callable[[str, int], None], user_data_dir: str = "") -> None:
    """model_id is repo/filename.gguf from HuggingFace — e.g. 'bartowski/Llama-3.2-3B-Instruct-GGUF/Llama-3.2-3B-Instruct-Q4_K_M.gguf'."""
    parts = model_id.split("/")
    if len(parts) < 3:
        raise ValueError(f"Expected 'owner/repo/filename.gguf', got: {model_id}")

    owner = parts[0]
    repo = parts[1]
    filename = "/".join(parts[2:])
    url = f"https://huggingface.co/{owner}/{repo}/resolve/main/{filename}"

    os.makedirs(_model_dir(user_data_dir), exist_ok=True)
    dest = os.path.join(_model_dir(user_data_dir), os.path.basename(filename))
    progress_cb(f"Downloading {os.path.basename(filename)}...", 0)
    download_file(url, dest, progress_cb)
    progress_cb(f"{os.path.basename(filename)} ready.", 100)


def _remove_model(model_id: str, user_data_dir: str = "") -> None:
    path = os.path.join(_model_dir(user_data_dir), os.path.basename(model_id))
    if os.path.exists(path):
        os.remove(path)


# ---------------------------------------------------------------------------
# LlamaCppProvider — implements LLMProvider via llama-server HTTP API
# ---------------------------------------------------------------------------

def is_embedding_file(path: str) -> bool:
    return "embed" in os.path.basename(path).lower()


class LlamaCppProvider:
    """
    Manages a llama-server subprocess and proxies LLM calls to its
    OpenAI-compatible HTTP API.
    """

    EMBEDDING_MODEL = "nomic-embed-text"

    def __init__(self, model_dir: str = "", port: int = _LLAMA_PORT, user_data_dir: str = ""):
        self._user_data_dir = user_data_dir
        self._model_dir = model_dir or _model_dir(user_data_dir)
        self._port = port
        self._base_url = f"http://{LOOPBACK}:{port}"
        self._server_proc: Optional[subprocess.Popen] = None
        self._current_model: Optional[str] = None
        self._ai_enabled = False
        self._ready_event = threading.Event()
        self._embeddings = EmbeddingServer(lambda: _server_binary(self._user_data_dir), self._embedding_file)
        # Text appended to the system prompt when json_mode is on. Backends must
        # not hardcode prompt text (rules.md 1.9) — LocalLLMManager refreshes this
        # from the user-editable "JSON Mode Instruction" PromptManager key before
        # each json_mode call; the import below only seeds the headless default.
        from core.prompt_manager import PromptManager
        self.json_mode_instruction: str = PromptManager.DEFAULT_PROMPTS.get(
            "JSON Mode Instruction", ""
        )
        # Start server in background thread — constructor returns immediately
        t = threading.Thread(target=self._try_start_with_any_model, daemon=True, name="llamacpp-startup")
        t.start()
        self._startup_thread = t

    def wait_for_ready(self, timeout: float = 120.0) -> bool:
        """Block until the server is healthy or timeout expires. Returns True if ready."""
        return self._ready_event.wait(timeout=timeout)

    @property
    def ai_enabled(self) -> bool:
        return self._embeddings.available() or self.chat_running

    @property
    def chat_running(self) -> bool:
        return self._ai_enabled and self._ping()

    def _ping(self) -> bool:
        try:
            requests.get(f"{self._base_url}/health", timeout=2)
            return True
        except Exception:
            return False

    def _try_start_with_any_model(self) -> None:
        chat_models = [path for path in self._find_gguf_files() if not is_embedding_file(path)]
        if chat_models:
            self._start_server_blocking(chat_models[0])
        self._ready_event.set()

    def _find_gguf_files(self) -> List[str]:
        if not os.path.isdir(self._model_dir):
            return []
        return sorted(
            os.path.join(self._model_dir, f)
            for f in os.listdir(self._model_dir)
            if f.endswith(".gguf")
        )

    def _start_server_blocking(self, model_path: str) -> None:
        """Start llama-server for the given model and wait until healthy (up to 120s)."""
        if self._server_proc and self._server_proc.poll() is None:
            self._server_proc.terminate()
            try:
                self._server_proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                self._server_proc.kill()

        cmd = _server_binary(self._user_data_dir)
        if not cmd:
            self._ready_event.set()
            return

        self._port = free_port(self._port)         # another program may already use 8080
        self._base_url = f"http://{LOOPBACK}:{self._port}"
        try:
            self._server_proc = subprocess.popen(
                [cmd, "--model", model_path, "--host", LOOPBACK, "--port", str(self._port), "--ctx-size", "8192"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                ends_with_app=True,
            )
            self._current_model = os.path.basename(model_path)
            # Poll until healthy — max 120s
            for _ in range(120):
                time.sleep(1)
                if self._server_proc.poll() is not None:
                    raise RuntimeError(f"llama-server stopped with code {self._server_proc.returncode}")
                if self._ping():
                    self._ai_enabled = True
                    break
        except Exception as exc:
            print(f"[LlamaCppProvider] Failed to start server: {exc}")
        finally:
            self._ready_event.set()

    # Alias so external callers can use the non-blocking form
    _start_server = _start_server_blocking

    def generate(
        self,
        prompt: str,
        system: str,
        model: str,
        *,
        stream_callback=None,
        abort_event=None,
        json_mode: bool = False,
        temperature: float = 0.7,
        num_predict: int = 2048,
        num_ctx: int = 8192,
        stop=None,
        images=None,
        **kwargs,
    ) -> str:
        if json_mode and self.json_mode_instruction:
            # Instruct the model via the system prompt rather than grammar-constrained
            # generation: grammar-constrained response_format causes extreme slowness
            # on many llama-server builds. Must happen before messages are built.
            system = (system + "\n\n" if system else "") + self.json_mode_instruction

        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        if images:
            content = [{"type": "text", "text": prompt}]
            for image in images:
                mime = image.get("mime_type") or "image/png"
                content.append({
                    "type": "image_url",
                    "image_url": {"url": f"data:{mime};base64,{image['data']}"},
                })
            messages.append({"role": "user", "content": content})
        else:
            messages.append({"role": "user", "content": prompt})

        payload: dict = {
            "model": self._current_model or "default",
            "messages": messages,
            "stream": True,
            "temperature": temperature,
            "max_tokens": num_predict,
        }
        if stop:
            payload["stop"] = stop

        full_response = ""
        try:
            with requests.post(
                f"{self._base_url}/v1/chat/completions",
                json=payload,
                stream=True,
                timeout=(15, 600),
            ) as resp:
                if resp.status_code != 200:
                    raise ConnectionError(f"llama-server error ({resp.status_code}): {resp.text}")
                # chunk_size=1 prevents buffering — each SSE line is yielded immediately
                for line in resp.iter_lines(chunk_size=1):
                    if abort_event and abort_event.is_set():
                        aborted = "\n[Process Aborted by User]"
                        if stream_callback:
                            stream_callback(aborted)
                        full_response += aborted
                        break
                    if line and line.startswith(b"data: "):
                        data = line[6:]
                        if data == b"[DONE]":
                            break
                        try:
                            chunk = json.loads(data)
                            txt = chunk["choices"][0]["delta"].get("content", "")
                            if txt:
                                full_response += txt
                                if stream_callback:
                                    stream_callback(txt)
                        except (json.JSONDecodeError, KeyError):
                            pass
        except Exception as exc:
            err = f"\n[Generation Error: {exc}]"
            if stream_callback:
                stream_callback(err)
            full_response += err
        return full_response

    def supports_model_capability(self, model: str, capability: str) -> bool:
        # This backend does not currently configure llama-server's required
        # multimodal projector, so advertising vision would be unsafe.
        return capability != "vision"

    def embed(self, text: str) -> List[float]:
        return self._embeddings.embed_batch([text])[0]

    def embed_batch(self, texts: List[str]) -> List[List[float]]:
        return self._embeddings.embed_batch(texts)

    def embedding_token_limit(self) -> int:
        return EMBEDDING_CONTEXT_TOKENS

    def _embedding_file(self) -> str:
        return next((path for path in self._find_gguf_files() if is_embedding_file(path)), "")

    def available_models(self) -> List[str]:
        return [os.path.basename(f) for f in self._find_gguf_files()]

    def preload_model(self, model_name: str) -> None:
        candidates = self._find_gguf_files()
        match = next((c for c in candidates if model_name in os.path.basename(c)), None)
        if match and os.path.basename(match) != self._current_model:
            # Restart in background — caller must not rely on synchronous completion
            self._ready_event.clear()
            self._ai_enabled = False
            t = threading.Thread(
                target=self._start_server_blocking, args=(match,), daemon=True, name="llamacpp-reload"
            )
            t.start()

    def unload_all_models(self) -> None:
        self._embeddings.stop()             # starts again when it is needed; the chat server stays

    def check_and_pull_embedding_model(self, progress_callback=None) -> None:
        pass  # Installed through AI Setup

    def calculate_completion_pll(self, prefix: str, completion: str, model: str) -> float:
        """Return LIBRA Eq. 1 PLL using exact completion logprobs."""
        return self.score_completion_logprobs(prefix, completion, model).score

    def score_completion_logprobs(
        self, prefix: str, completion: str, model: str
    ) -> CompletionLogprobResult:
        active_model = self._current_model or model or "default"
        try:
            return fetch_openai_completion_logprobs(
                self._base_url,
                prefix,
                completion,
                active_model,
                provider_name="LlamaCppProvider",
            )
        except RuntimeError as openai_exc:
            try:
                return self._score_native_prompt_logprobs(prefix, completion)
            except RuntimeError as native_exc:
                raise RuntimeError(
                    "LOGPROBS_UNSUPPORTED: llama.cpp exact scoring failed through both "
                    f"OpenAI echo ({openai_exc}) and native prompt probabilities "
                    f"({native_exc})."
                ) from native_exc

    def _score_native_prompt_logprobs(
        self, prefix: str, completion: str
    ) -> CompletionLogprobResult:
        payload = {
            "prompt": prefix + completion,
            "n_predict": 0,
            "temperature": 0,
            "n_probs": 0,
            "echo": True,
        }
        try:
            resp = requests.post(
                f"{self._base_url}/completion",
                json=payload,
                timeout=(_LOGPROB_CONNECT_TIMEOUT, _LOGPROB_READ_TIMEOUT),
            )
            resp.raise_for_status()
            data = resp.json()
        except requests.exceptions.RequestException as exc:
            raise RuntimeError(f"native HTTP error: {exc}") from exc

        raw_items = (
            data.get("prompt_probs")
            or data.get("prompt_probabilities")
            or data.get("prompt_logprobs")
            or []
        )
        if not isinstance(raw_items, list) or not raw_items:
            raise RuntimeError("native response did not include prompt probabilities")

        expected = prefix + completion
        cursor = 0
        selected: list[TokenLogprob] = []
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            token = item.get("tok_str") or item.get("token") or item.get("text")
            value = item.get("logprob")
            if value is None and item.get("prob") is not None:
                value = math.log(float(item["prob"]))
            if token is None or value is None:
                continue
            token = str(token)
            start = cursor
            end = start + len(token)
            cursor = end
            if end > len(prefix):
                selected.append(TokenLogprob(token=token, logprob=float(value), start=start, end=end))

        if cursor != len(expected):
            raise RuntimeError("native prompt tokens did not reconstruct prompt+completion")
        if not selected:
            raise RuntimeError("native response included no completion token logprobs")

        score = sum(item.logprob for item in selected) / len(selected)
        return CompletionLogprobResult(
            score=score,
            token_logprobs=selected,
            mode="llamacpp_native_prompt",
            exact=True,
            prompt=prefix,
            completion=completion,
            diagnostics={
                "endpoint": f"{self._base_url}/completion",
                "completion_token_count": len(selected),
            },
        )

    def _get_next_token_logprobs(
        self, prefix: str, model: str, top_k: int = 100
    ) -> dict[str, float]:
        try:
            return fetch_openai_next_token_logprobs(
                self._base_url,
                prefix,
                self._current_model or model or "default",
                top_k=top_k,
                provider_name="LlamaCppProvider",
            )
        except RuntimeError as openai_exc:
            try:
                return self._get_native_next_token_logprobs(prefix, top_k=top_k)
            except RuntimeError as native_exc:
                raise RuntimeError(
                    "LOGPROBS_UNAVAILABLE: llama.cpp scoring failed through both "
                    f"OpenAI /v1/completions ({openai_exc}) and native /completion "
                    f"({native_exc})."
                ) from native_exc

    def _get_native_next_token_logprobs(
        self, prefix: str, top_k: int = 100
    ) -> dict[str, float]:
        payload = {
            "prompt": prefix,
            "n_predict": 1,
            "temperature": 0,
            "n_probs": top_k,
            "stream": False,
        }
        try:
            resp = requests.post(
                f"{self._base_url}/completion",
                json=payload,
                timeout=(_LOGPROB_CONNECT_TIMEOUT, _LOGPROB_READ_TIMEOUT),
            )
            resp.raise_for_status()
            data = resp.json()
            probabilities = data.get("completion_probabilities") or []
            if not probabilities:
                raise RuntimeError("'completion_probabilities' missing or empty.")
            first = probabilities[0] if isinstance(probabilities[0], dict) else {}
            raw_probs = (
                first.get("probs")
                or first.get("top_logprobs")
                or first.get("probabilities")
                or []
            )
            normalized = normalize_top_logprobs(raw_probs)
            if normalized:
                return normalized

            token = first.get("tok_str") or first.get("token") or first.get("content")
            prob = first.get("prob")
            if token is not None and prob is not None:
                return {str(token): math.log(float(prob))}
            raise RuntimeError("could not parse native completion probabilities.")
        except requests.exceptions.RequestException as exc:
            raise RuntimeError(
                f"[LlamaCppProvider] native /completion HTTP error: {exc}"
            ) from exc
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise RuntimeError(
                f"[LlamaCppProvider] native /completion parse error: {exc}"
            ) from exc

    def shutdown(self) -> None:
        self._embeddings.stop()
        if self._server_proc and self._server_proc.poll() is None:
            self._server_proc.terminate()
            try:
                self._server_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._server_proc.kill()
            self._server_proc = None
        self._ai_enabled = False


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------

def make_llamacpp_backend_spec(user_data_dir: str = "") -> BackendSpec:
    def _is() -> bool:
        return _is_installed(user_data_dir)

    def _ver() -> Optional[str]:
        return _get_version(user_data_dir)

    def _inst(cb: Callable) -> None:
        _install(cb, user_data_dir)

    def _uninst(cb: Callable) -> None:
        _uninstall(cb, user_data_dir)

    def _list() -> List[ModelInfo]:
        return _list_installed_models(user_data_dir)

    def _pull(model_id: str, cb: Callable) -> None:
        _pull_model(model_id, cb, user_data_dir)

    def _remove(model_id: str) -> None:
        _remove_model(model_id, user_data_dir)

    return BackendSpec(
        id="llamacpp",
        name="llama.cpp",
        description=(
            "Runs models locally via llama-server (OpenAI-compatible API). "
            "Good for power users who want direct model control without Ollama."
        ),
        homepage_url="https://github.com/ggerganov/llama.cpp",
        is_installed=_is,
        get_version=_ver,
        install=_inst,
        uninstall=_uninst,
        list_installed_models=_list,
        catalog=LLAMACPP_CATALOG,
        pull_model=_pull,
        remove_model=_remove,
        create_provider=lambda: LlamaCppProvider(user_data_dir=user_data_dir),
        sort_order=1,
        install_notes=(
            "llama-server is installed to <user data>/bin/llamacpp/ — no PATH changes needed.\n"
            "Next: download at least one embedding model and one chat model below.\n"
            "GPU note: this installs the CPU build. For NVIDIA GPU acceleration, "
            "install CUDA and download the CUDA build from the llama.cpp releases page. "
            "For AMD GPU, install ROCm and use the ROCm build."
        ),
    )

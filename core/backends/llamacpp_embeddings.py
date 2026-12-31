"""The llama.cpp server that turns text into vectors.

llama-server does either chat or embeddings, never both in one process, so vectors get their own
server. It starts on the first request and stops with the provider or when memory is needed.
"""
from __future__ import annotations

import os
import threading
import time
from typing import Callable, List, Optional

import requests

from core.backends.embedding_errors import EmbeddingServerUnavailable, refused
from core.utils import subprocess_utils as subprocess
from core.utils.local_services import LOOPBACK, free_port

START_PORT = 8180
START_SECONDS = 60
CONTEXT_TOKENS = 2048           # what nomic-embed-text was trained with
BATCH = 16


class EmbeddingServer:
    def __init__(self, binary: Callable[[], Optional[str]], model_file: Callable[[], str]) -> None:
        self._binary, self._model_file = binary, model_file
        self._lock = threading.RLock()
        self._process: Optional[subprocess.Popen] = None
        self._url = ""

    def available(self) -> bool:
        return bool(self._binary() and self._model_file())

    def embed_batch(self, texts: List[str]) -> List[List[float]]:
        with self._lock:                        # one server, and it must not be stopped mid-request
            self._ensure_running()
            vectors: List[List[float]] = []
            for start in range(0, len(texts), BATCH):
                vectors += self._request(texts[start:start + BATCH])
            return vectors

    def stop(self) -> None:
        with self._lock:
            process, self._process = self._process, None
            if process is None or process.poll() is not None:
                return
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()

    def _request(self, texts: List[str]) -> List[List[float]]:
        try:
            response = requests.post(f"{self._url}/v1/embeddings", json={"model": "default", "input": texts},
                                     timeout=(10, 300))
        except requests.RequestException as exc:
            raise EmbeddingServerUnavailable(f"Embedding failed: {exc}") from exc
        if response.status_code == 200:
            return [row["embedding"] for row in sorted(response.json()["data"], key=lambda row: row["index"])]
        raise refused(response.status_code, response.text, "the llama.cpp server")      # callers find and split it

    def _ensure_running(self) -> None:
        if self._process is not None and self._process.poll() is None:
            return
        binary, model = self._binary(), self._model_file()
        if not binary or not model:
            raise RuntimeError("Embedding failed: no embedding model is installed for llama.cpp.")
        port = free_port(START_PORT)
        self._url = f"http://{LOOPBACK}:{port}"
        size = str(CONTEXT_TOKENS)
        self._process = subprocess.popen(
            [binary, "--model", model, "--embeddings", "--host", LOOPBACK, "--port", str(port),
             "--ctx-size", size, "--batch-size", size, "--ubatch-size", size, "--parallel", "1"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, ends_with_app=True)
        deadline = time.monotonic() + START_SECONDS
        while time.monotonic() < deadline and self._process.poll() is None:
            try:
                if requests.get(f"{self._url}/health", timeout=2).status_code == 200:
                    return
            except requests.RequestException:
                pass
            time.sleep(0.2)
        self.stop()
        raise RuntimeError(f"Embedding failed: llama.cpp could not load {os.path.basename(model)}.")

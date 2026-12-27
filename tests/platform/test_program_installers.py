"""The optional programs AI Setup installs, using small copies of the real archive layouts."""
import io
import os
import sys
import tarfile
import types
import zipfile

import pytest

from core.backends import llamacpp_backend, ollama_backend, tts_backend
from core.utils import local_services, program_download, subprocess_utils
from core.utils.cancellation import OperationCancelled, cancel_scope


def _zip(path, names):
    with zipfile.ZipFile(path, "w") as bundle:
        for name in names:
            bundle.writestr(name, b"" if name.endswith("/") else name.encode())


def _tar(path, names):
    with tarfile.open(path, "w:gz") as bundle:
        for name in names:
            info = tarfile.TarInfo(name)
            info.size = len(name)
            bundle.addfile(info, io.BytesIO(name.encode()))


@pytest.fixture
def offline(monkeypatch):
    """Serve a local archive instead of the network, keeping every other step real."""
    def serve(module, archive):
        def fake(url, destination, progress, *, sha256="", cancelled=None):
            assert url.startswith("https://") and len(sha256) == 64
            os.makedirs(os.path.dirname(destination), exist_ok=True)
            with open(archive, "rb") as source, open(destination, "wb") as target:
                target.write(source.read())
            progress("done", 100)
        monkeypatch.setattr(module, "download_file", fake)
    return serve


def test_llama_windows_zip_without_a_top_folder(tmp_path, monkeypatch, offline):
    archive = tmp_path / "llama.zip"
    _zip(archive, ["ggml-base.dll", "llama-server.exe", "llama.dll"])
    offline(llamacpp_backend, archive)
    monkeypatch.setattr(llamacpp_backend.platform, "system", lambda: "Windows")
    monkeypatch.setattr(llamacpp_backend.platform, "machine", lambda: "AMD64")
    llamacpp_backend._install(lambda *_: None, str(tmp_path / "data"))
    installed = tmp_path / "data" / "bin" / "llamacpp"
    assert {p.name for p in installed.iterdir()} == {"ggml-base.dll", "llama-server.exe", "llama.dll"}
    assert llamacpp_backend._server_binary(str(tmp_path / "data")).endswith("llama-server.exe")


def test_llama_linux_archive_with_a_top_folder(tmp_path, monkeypatch, offline):
    archive = tmp_path / "llama.tar.gz"
    _tar(archive, ["llama-b1/llama-server", "llama-b1/libllama.so"])
    offline(llamacpp_backend, archive)
    monkeypatch.setattr(llamacpp_backend.platform, "system", lambda: "Linux")
    monkeypatch.setattr(llamacpp_backend.platform, "machine", lambda: "x86_64")
    llamacpp_backend._install(lambda *_: None, str(tmp_path / "data"))
    server = tmp_path / "data" / "bin" / "llamacpp" / "llama-server"
    assert server.is_file()
    assert (server.parent / "libllama.so").is_file()


def test_piper_keeps_its_libraries_and_speech_data(tmp_path, monkeypatch, offline):
    archive = tmp_path / "piper.zip"
    _zip(archive, ["piper/", "piper/piper.exe", "piper/onnxruntime.dll", "piper/espeak-ng-data/en_dict"])
    offline(tts_backend, archive)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(tts_backend.platform, "system", lambda: "Windows")
    data = str(tmp_path / "data")
    legacy = tmp_path / "data" / "bin" / "piper"           # an earlier version saved a bare program here
    legacy.parent.mkdir(parents=True)
    legacy.write_bytes(b"old")
    tts_backend.install_piper(lambda *_: None, data)
    program = tts_backend.get_piper_binary(data)
    assert program == os.path.join(data, "bin", "piper", "piper.exe")
    assert os.path.isfile(os.path.join(os.path.dirname(program), "espeak-ng-data", "en_dict"))


def test_an_installed_voice_is_the_one_that_speaks(tmp_path, monkeypatch):
    from core import tts_engine
    from core.registries.voice_registry import VoiceRegistry
    from core.utils import app_paths
    monkeypatch.setenv(app_paths.DATA_DIR_ENV, str(tmp_path))
    voice = tmp_path / "tts" / "en_US-lessac-medium.onnx"
    voice.parent.mkdir()
    voice.write_bytes(b"voice")
    assert str(voice) in VoiceRegistry().get_available_voices().values()
    calls = []
    monkeypatch.setattr(tts_engine, "get_piper_binary", lambda: "/bin/piper")
    monkeypatch.setattr(tts_engine.subprocess, "run", lambda cmd, **kwargs: (
        calls.append((cmd, kwargs)), types.SimpleNamespace(returncode=0, stderr=b""))[1])
    assert tts_engine.generate_audio("Hello.", str(tmp_path / "audio" / "a.wav"), str(voice)) is True
    cmd, kwargs = calls[0]
    assert os.path.normpath(os.path.join(kwargs["cwd"], cmd[2])) == str(voice)
    assert "AI Setup" in tts_engine.generate_audio("Hello.", str(tmp_path / "a.wav"), "missing.onnx")


@pytest.mark.parametrize("name", ["../evil.exe", "/evil.exe", "C:/evil.exe", "a/../../evil.exe"])
def test_archives_cannot_write_outside_their_folder(tmp_path, name):
    archive = tmp_path / "bad.zip"
    _zip(archive, ["ok.txt", name])
    with pytest.raises(RuntimeError):
        program_download.extract_program(str(archive), str(tmp_path / "out" / "program"))
    assert not (tmp_path / "out" / "program").exists() and not list(tmp_path.rglob("evil.exe"))


def test_an_archive_without_the_program_keeps_the_installed_version(tmp_path):
    archive, installed = tmp_path / "new.zip", tmp_path / "piper"
    installed.mkdir()
    (installed / "piper").write_text("works")
    _zip(archive, ["readme.txt", "piper-renamed"])
    with pytest.raises(RuntimeError, match="nothing was changed"):
        program_download.extract_program(str(archive), str(installed), "piper")
    assert (installed / "piper").read_text() == "works"


def test_ollama_installer_runs_silently_only_when_signed(tmp_path, monkeypatch):
    commands, answers = [], ["HashMismatch|CN=Someone"]
    monkeypatch.setattr(ollama_backend, "download_file", lambda url, dest, cb: open(dest, "wb").close())
    monkeypatch.setattr(ollama_backend, "_is_installed", lambda: True)

    def run(cmd, **kwargs):
        commands.append(cmd)
        return types.SimpleNamespace(stdout=answers[0], returncode=0)
    monkeypatch.setattr(ollama_backend.subprocess, "run", run)
    monkeypatch.setattr(ollama_backend.subprocess, "run_cancellable", lambda cmd, **_: (
        commands.append(cmd), subprocess_utils.CommandResult(returncode=0))[1])
    with pytest.raises(RuntimeError, match="could not confirm"):
        ollama_backend._install_windows(lambda *_: None)
    assert len(commands) == 1
    answers[0] = "Valid|CN=Ollama Inc., O=Ollama Inc."
    ollama_backend._install_windows(lambda *_: None)
    assert commands[-1][1:] == ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"]


def test_ollama_on_linux_asks_the_desktop_or_shows_the_command(monkeypatch):
    commands = []
    monkeypatch.setattr(ollama_backend, "download_file", lambda url, dest, cb: open(dest, "wb").close())
    monkeypatch.setattr(ollama_backend.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(ollama_backend.subprocess, "run_cancellable", lambda cmd, **_: (
        commands.append(cmd), subprocess_utils.CommandResult(returncode=0))[1])
    ollama_backend._install_linux(lambda *_: None)
    assert commands[0][:2] == ["/usr/bin/pkexec", "/usr/bin/sh"] and commands[0][2].endswith("install.sh")
    monkeypatch.setattr(ollama_backend.subprocess, "run_cancellable", lambda cmd, **_:
                        subprocess_utils.CommandResult(cancelled=True, still_running=[42]))
    with pytest.raises(OperationCancelled, match="still open"):
        ollama_backend._install_linux(lambda *_: None)
    monkeypatch.setattr(ollama_backend.shutil, "which", lambda name: None)
    with pytest.raises(RuntimeError, match="curl -fsSL"):
        ollama_backend._install_linux(lambda *_: None)


@pytest.mark.parametrize("events, error", [
    ([{"status": "pulling", "total": 10, "completed": 5}, {"error": "no space left on device"}], "no space left"),
    ([{"status": "pulling", "total": 10, "completed": 5}], "before m was complete"),
    ([{"status": "success"}], "")])
def test_an_ollama_model_is_ready_only_when_ollama_says_so(monkeypatch, events, error):
    monkeypatch.setattr(ollama_backend, "_ensure_server_running", lambda: None)
    monkeypatch.setattr(ollama_backend, "_pull_events", lambda _model: iter(events))
    seen = []
    if error:
        with pytest.raises(RuntimeError, match=error):
            ollama_backend._pull_model("m", lambda *a: seen.append(a))
        assert not any("ready" in text for text, _ in seen)
    else:
        ollama_backend._pull_model("m", lambda *a: seen.append(a))
        assert seen[-1] == ("m ready.", 100)


def test_an_ollama_pull_can_be_cancelled_while_ollama_is_silent(monkeypatch):
    import threading
    import time
    stop = threading.Event()
    monkeypatch.setattr(ollama_backend, "_ensure_server_running", lambda: None)
    monkeypatch.setattr(ollama_backend, "_pull_events", lambda _model: (time.sleep(5) for _ in range(1)))
    threading.Timer(0.3, stop.set).start()
    began = time.monotonic()
    with pytest.raises(OperationCancelled, match="continues from there"), cancel_scope(stop.is_set):
        ollama_backend._pull_model("m", lambda *_: None)
    assert time.monotonic() - began < 2


@pytest.mark.parametrize("value, expected", [
    ("", "http://127.0.0.1:11434"), ("0.0.0.0", "http://127.0.0.1:11434"),
    ("0.0.0.0:9000", "http://127.0.0.1:9000"), ("http://box:1234", "http://box:1234"),
    ("[::1]:11434", "http://[::1]:11434"), ("https://ai.example", "https://ai.example:443")])
def test_ollama_address(monkeypatch, value, expected):
    monkeypatch.setenv("OLLAMA_HOST", value)
    assert local_services.ollama_base_url() == expected


def test_a_busy_port_is_avoided():
    import socket
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        taken = other.getsockname()[1]
        assert local_services.free_port(taken) != taken


def test_programs_are_found_in_their_usual_windows_folder(tmp_path, monkeypatch):
    office = tmp_path / "LibreOffice" / "program" / "soffice.exe"
    monkeypatch.setattr(program_download.shutil, "which", lambda _: None)
    monkeypatch.setattr(program_download, "_windows_candidates", lambda *_: [str(office)])
    monkeypatch.setattr(sys, "platform", "win32")
    assert program_download.find_program("soffice") == ""
    office.parent.mkdir(parents=True)
    office.write_bytes(b"")
    assert program_download.find_program("soffice") == str(office)


def test_zotero_folder_chosen_in_zotero(tmp_path, monkeypatch):
    from plugins.zotero import zotero_db
    data = tmp_path / "Meine Bücher"
    data.mkdir()
    (data / "zotero.sqlite").write_bytes(b"")
    profile = tmp_path / "home" / ".zotero" / "zotero" / "abc.default"
    profile.mkdir(parents=True)
    import json
    (profile / "prefs.js").write_text(
        'user_pref("extensions.zotero.dataDir", %s);\nuser_pref("extensions.zotero.useDataDir", true);\n'
        % json.dumps(str(data)), encoding="utf-8")
    monkeypatch.delenv("ZOTERO_DB_PATH", raising=False)
    monkeypatch.setattr(zotero_db.os.path, "expanduser", lambda _: str(tmp_path / "home"))
    assert zotero_db._find_zotero_db() == str(data / "zotero.sqlite")
    assert zotero_db.ZoteroDB()._query("SELECT 1") == [(1,)]


def test_speech_model_installed_by_ai_setup_is_used(tmp_path):
    from core.services.document.video_transcription_service import VideoTranscriptionService
    service = VideoTranscriptionService.__new__(VideoTranscriptionService)
    service.model_name, service.models_root = "small", str(tmp_path)
    assert service._installed_model_dir() == ""
    (tmp_path / "whisper_small").mkdir()
    (tmp_path / "whisper_small" / "model.bin").write_bytes(b"")
    assert service._installed_model_dir() == str(tmp_path / "whisper_small")

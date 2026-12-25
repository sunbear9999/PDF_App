import json
from pathlib import Path
import shutil
import subprocess
from threading import RLock
from unittest.mock import Mock

import pytest

from core.services.document import transcript_export as exports
from core.services.document.video_transcription_service import VideoTranscriptionService


SEGMENTS = [
    {"start": 0.125, "end": 0.75, "text": "Café — hello!"},
    {"start": 1.0, "end": 1.9, "text": "Second line."},
]


@pytest.mark.parametrize("current_path,segments,error", [
    ("different.mp4", SEGMENTS, "source changed"),
    ("source.mp4", [], "No transcript"),
])
def test_saved_source_export_rejects_removed_source_or_missing_transcript(tmp_path, current_path, segments, error):
    pm = Mock()
    pm.db_lock = RLock()
    pm.get_source_path.return_value = str(tmp_path / current_path)
    pm.get_video_transcript.return_value = {"segments": segments}
    destination = tmp_path / "previous.txt"
    destination.write_text("Keep this export")
    service = VideoTranscriptionService(pm)
    with pytest.raises(ValueError, match=error):
        service.export_source_transcript("id", str(tmp_path / "source.mp4"), destination, "txt")
    assert destination.read_text() == "Keep this export"


@pytest.mark.parametrize("format_id", ["txt", "srt", "vtt"])
def test_exports_all_unicode_text_and_timing(tmp_path, format_id):
    target = tmp_path / f"transcript.{format_id}"
    exports.export_transcript(tmp_path / "missing-media.mp4", SEGMENTS, target, format_id)
    content = target.read_text()
    assert "Café — hello!" in content and "Second line." in content
    if format_id == "txt":
        assert content == "Café — hello!\nSecond line.\n"
    else:
        separator = "," if format_id == "srt" else "."
        assert f"00:00:00{separator}125 --> 00:00:00{separator}750" in content
        assert f"00:00:01{separator}000 --> 00:00:01{separator}900" in content
        assert content.startswith("WEBVTT\n\n") == (format_id == "vtt")


def test_preserves_original_and_rejects_hardlink_destination(tmp_path):
    source = tmp_path / "original.wav"
    source.write_bytes(b"original")
    alias = tmp_path / "alias.wav"
    alias.hardlink_to(source)
    for target in (source, alias):
        with pytest.raises(ValueError, match="original source"):
            exports.export_transcript(source, SEGMENTS, target, "txt")
    assert source.read_bytes() == b"original"


@pytest.mark.parametrize("segments", [[], [{"start": float("nan"), "end": 1, "text": "bad"}],
                                     [{"start": 2, "end": 1, "text": "bad"}]])
def test_invalid_transcript_preserves_existing_output_and_cleans_staging(tmp_path, segments):
    target = tmp_path / "existing.srt"
    target.write_text("previous export")
    with pytest.raises(ValueError):
        exports.export_transcript(tmp_path / "source.mp4", segments, target, "srt")
    assert target.read_text() == "previous export"
    assert list(tmp_path.iterdir()) == [target]


def test_missing_ffmpeg_is_actionable_and_preserves_output(tmp_path, monkeypatch):
    target = tmp_path / "copy.mkv"
    target.write_text("previous export")
    monkeypatch.setattr(exports, "find_program", lambda *_: None)
    with pytest.raises(RuntimeError, match="transcript-only"):
        exports.export_transcript(tmp_path / "source.mp4", SEGMENTS, target, "media")
    assert target.read_text() == "previous export"
    assert list(tmp_path.iterdir()) == [target]


def test_cancellation_kills_mux_and_preserves_destination(tmp_path, monkeypatch):
    source, target = tmp_path / "source.wav", tmp_path / "output.mka"
    source.write_bytes(b"source")
    target.write_bytes(b"previous")
    process = Mock()
    process.wait.side_effect = [subprocess.TimeoutExpired("ffmpeg", 0.2), 0]
    process.poll.return_value = None
    monkeypatch.setattr(exports, "find_program", lambda *_: "ffmpeg")
    monkeypatch.setattr(exports.subprocess, "popen", lambda *a, **k: process)
    with pytest.raises(RuntimeError, match="cancelled"):
        exports.export_transcript(source, SEGMENTS, target, "media",
                                  cancel_check=lambda: process.wait.call_count > 0)
    process.kill.assert_called_once()
    assert target.read_bytes() == b"previous"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["output.mka", "source.wav"]


def _probe(path):
    return json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_streams", "-show_packets", "-show_data_hash", "sha256",
        "-of", "json", str(path),
    ]))


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg unavailable")
@pytest.mark.parametrize("video", [False, True])
def test_real_media_copy_has_exact_av_packets_and_selectable_transcript(tmp_path, video):
    source = tmp_path / ("original.mkv" if video else "original.wav")
    target = tmp_path / ("export.mkv" if video else "export.mka")
    command = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=2"]
    if video:
        command += ["-f", "lavfi", "-i", "color=size=64x64:duration=2", "-c:v", "mpeg4"]
    subprocess.run(command + ["-c:a", "pcm_s16le", "-y", str(source)], check=True)
    original_bytes = source.read_bytes()
    memory = Mock()
    memory.reserve.return_value.ok = True
    exports.export_transcript(source, SEGMENTS, target, "media", memory_manager=memory)
    before, after = _probe(source), _probe(target)
    for kind in ("audio", "video") if video else ("audio",):
        def hashes(probe):
            index = next(s["index"] for s in probe["streams"] if s["codec_type"] == kind)
            return [p["data_hash"] for p in probe["packets"] if p["stream_index"] == index]
        assert hashes(before) == hashes(after)
    subtitle = next(s for s in after["streams"] if s["codec_type"] == "subtitle")
    assert subtitle["disposition"]["default"] == 1
    text = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(target),
                                    "-map", "0:s:0", "-f", "srt", "-"]).decode()
    assert "Café — hello!" in text and "Second line." in text
    assert "00:00:00,125 --> 00:00:00,750" in text
    assert source.read_bytes() == original_bytes
    memory.reserve.assert_called_once()
    memory.unregister_consumer.assert_called_once_with(memory.register_consumer.call_args.args[0].id)
